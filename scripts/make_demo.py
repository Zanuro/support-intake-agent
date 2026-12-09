# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=11"]
# ///
"""Draw the demo video from the timeline `python -m intake_agent.demo` wrote (`make demo`).

    uv run scripts/make_demo.py build/demo/timeline.json public/demo

The edge of the demo: Pillow draws one 1280x720 PNG per segment (title card, or a turn's caption
with the live ticket panel) and the poster; ffmpeg pads each segment's audio to the segment's
length, joins them and encodes one H.264 (`-tune stillimage`) + AAC MP4, plus one short MP4 per
conversation (`clips/<name>.mp4`, its title card and turns) for the page's per-path players.
Pairing, panel state, caption wrapping and timing were all decided in `intake_agent.demo`
(unit-tested); this script only draws. Pillow comes from the inline metadata above, not the project's dependencies.

Exit 0 when the video is written, 1 when ffmpeg fails, 2 when ffmpeg or the timeline is missing.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1280, 720
FPS = 10
SAMPLE_RATE = 24000  # Kokoro's rate; the 16 kHz customer clips are resampled up
VIDEO_NAME = "nimbus-demo.mp4"
POSTER_NAME = "poster.png"
CLIPS_DIR = "clips"
EXIT_FFMPEG_FAILED = 1
EXIT_USAGE = 2

# The site's light palette (public/styles.css).
BG = "#f6f7f9"
SURFACE = "#ffffff"
SURFACE_2 = "#eef1f5"
TEXT = "#1b1f24"
MUTED = "#5d6673"
BORDER = "#d9dee5"
ACCENT = "#1f6feb"
CUSTOMER = "#dbe9ff"
NOTE = "#fff4d6"
NOTE_TEXT = "#6b4e00"
STATUS_COLOURS = {"complete": "#1a7f37", "in progress": ACCENT}

REGULAR_FONTS = ["/System/Library/Fonts/Supplemental/Arial.ttf", "DejaVuSans.ttf"]
BOLD_FONTS = ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "DejaVuSans-Bold.ttf"]


class DemoBuildError(Exception):
    """A step of the build failed; the message says which and why."""


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: uv run scripts/make_demo.py <timeline.json> <site folder>", file=sys.stderr)
        return EXIT_USAGE
    timeline_path, site = Path(argv[0]), Path(argv[1])
    if shutil.which("ffmpeg") is None:
        print("Cannot build the demo video: ffmpeg is not installed (brew install ffmpeg).",
              file=sys.stderr)
        return EXIT_USAGE
    try:
        video = json.loads(timeline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot build the demo video: no usable timeline at {timeline_path} ({exc}). "
              "Run `make demo` (it writes the timeline first).", file=sys.stderr)
        return EXIT_USAGE
    try:
        with tempfile.TemporaryDirectory(prefix="nimbus-demo-") as scratch:
            build(video, site, Path(scratch))
    except DemoBuildError as exc:
        print(f"Demo video not built: {exc}", file=sys.stderr)
        return EXIT_FFMPEG_FAILED
    except OSError as exc:
        print(f"Demo video not built: cannot write {exc.filename}: {exc.strerror}",
              file=sys.stderr)
        return EXIT_FFMPEG_FAILED
    return 0


def build(video: dict, site: Path, scratch: Path) -> None:
    segments = video["segments"]
    fonts = Fonts()
    frames, sounds = [], []
    for number, segment in enumerate(segments, start=1):
        frame = scratch / f"frame-{number:03d}.png"
        image = title_card(segment, video, fonts) if segment["kind"] == "title" else turn_frame(
            segment, video, fonts
        )
        image.save(frame)
        frames.append((frame, segment["seconds"]))
        sound = scratch / f"sound-{number:03d}.wav"
        padded_audio(segment["audio"], segment["seconds"], sound)
        sounds.append(sound)
    site.mkdir(parents=True, exist_ok=True)
    poster(video, fonts).save(site / POSTER_NAME)
    target = site / VIDEO_NAME
    total = encode_part(frames, sounds, scratch / "all", target)
    size_mb = target.stat().st_size / 1_000_000
    print(f"{target}: {total:.1f} s ({total / 60:.1f} min), {size_mb:.1f} MB, "
          f"{len(segments)} segments; poster {site / POSTER_NAME}")
    names = list(dict.fromkeys(segment["name"] for segment in segments))
    for name in names:
        picked = [i for i, segment in enumerate(segments) if segment["name"] == name]
        clip = site / CLIPS_DIR / f"{name}.mp4"
        clip.parent.mkdir(parents=True, exist_ok=True)
        seconds = encode_part([frames[i] for i in picked], [sounds[i] for i in picked],
                              scratch / name, clip)
        print(f"{clip}: {seconds:.1f} s, {clip.stat().st_size / 1_000_000:.1f} MB")


def encode_part(frames: list[tuple[Path, float]], sounds: list[Path], scratch: Path,
                target: Path) -> float:
    """The given segments as one MP4 at `target`; returns its length in seconds."""
    scratch.mkdir(parents=True, exist_ok=True)
    audio = joined_audio(sounds, scratch)
    total = sum(s for _, s in frames)
    encode(frames, audio, total, scratch, target)
    return total


# --- drawing ----------------------------------------------------------------------------------


class Fonts:
    def __init__(self) -> None:
        self._cache: dict[tuple[bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def get(self, size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        key = (bold, size)
        if key not in self._cache:
            self._cache[key] = _load_font(BOLD_FONTS if bold else REGULAR_FONTS, size)
        return self._cache[key]


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (WIDTH, HEIGHT), BG)
    return image, ImageDraw.Draw(image)


def header(draw: ImageDraw.ImageDraw, fonts: Fonts, right: str) -> None:
    draw.rectangle((0, 0, WIDTH, 64), fill=SURFACE)
    draw.line((0, 64, WIDTH, 64), fill=BORDER, width=1)
    draw.text((40, 32), "Nimbus Gear support intake", font=fonts.get(24, bold=True), fill=TEXT,
              anchor="lm")
    draw.text((WIDTH - 40, 32), right, font=fonts.get(20), fill=MUTED, anchor="rm")


def footer(draw: ImageDraw.ImageDraw, fonts: Fonts, stack: str) -> None:
    draw.text((40, HEIGHT - 26), f"Recorded on {stack}.", font=fonts.get(16), fill=MUTED,
              anchor="lm")


def pill(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font, fill: str,
         colour: str) -> int:
    """A rounded label; returns its width."""
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    width, height = right - left + 28, bottom - top + 14
    x, y = xy
    draw.rounded_rectangle((x, y, x + width, y + height), radius=height // 2, fill=fill)
    draw.text((x + 14, y + height // 2), text, font=font, fill=colour, anchor="lm")
    return width


def title_card(segment: dict, video: dict, fonts: Fonts) -> Image.Image:
    image, draw = canvas()
    header(draw, fonts, f"Conversation {segment['label']}")
    draw.text((80, 170), segment["heading"], font=fonts.get(50, bold=True), fill=TEXT)
    draw.text((80, 250), "What it shows", font=fonts.get(22, bold=True), fill=ACCENT)
    y = 300
    for line in segment["lines"]:
        draw.ellipse((84, y + 11, 96, y + 23), fill=ACCENT)
        y = wrapped(draw, (112, y), line, fonts.get(28), TEXT, width=1080, line_height=40) + 16
    footer(draw, fonts, video["stack"])
    return image


def wrapped(draw, xy, text: str, font, fill: str, *, width: int, line_height: int) -> int:
    """Draw `text` broken to `width` pixels; returns the y after the last line (for bullets,
    whose length the timeline doesn't control)."""
    x, y = xy
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=font) > width:
            draw.text((x, y), line, font=font, fill=fill)
            y += line_height
            line = word
        else:
            line = trial
    draw.text((x, y), line, font=font, fill=fill)
    return y + line_height


def turn_frame(segment: dict, video: dict, fonts: Fonts) -> Image.Image:
    image, draw = canvas()
    header(draw, fonts, f"{segment['label']} · {segment['conversation']}")
    caption(draw, segment, fonts)
    ticket_panel(draw, segment["panel"], fonts)
    footer(draw, fonts, video["stack"])
    return image


def caption(draw: ImageDraw.ImageDraw, segment: dict, fonts: Fonts) -> None:
    box = (40, 92, 800, 660)
    draw.rounded_rectangle(box, radius=16, fill=SURFACE, outline=BORDER)
    customer = segment["heading"] == "Customer"
    pill(draw, (68, 116), segment["heading"], fonts.get(22, bold=True),
         CUSTOMER if customer else SURFACE_2, ACCENT if customer else TEXT)
    font = caption_font(draw, segment["lines"], fonts, max_width=box[2] - box[0] - 56)
    y = 178
    for line in segment["lines"]:
        draw.text((68, y), line, font=font, fill=TEXT)
        y += round(font.size * 1.42)


def caption_font(draw, lines: list[str], fonts: Fonts, *, max_width: int):
    """28 px, smaller only if a wrapped line is still too wide for the box."""
    for size in (28, 26, 24, 22):
        font = fonts.get(size)
        if all(draw.textlength(line, font=font) <= max_width for line in lines):
            return font
    return fonts.get(22)


def ticket_panel(draw: ImageDraw.ImageDraw, panel: dict, fonts: Fonts) -> None:
    left, top, right, bottom = 830, 92, 1240, 660
    draw.rounded_rectangle((left, top, right, bottom), radius=16, fill=SURFACE, outline=BORDER)
    draw.text((left + 24, top + 34), "Live ticket", font=fonts.get(24, bold=True), fill=TEXT,
              anchor="lm")
    status = panel["status"]
    colour = STATUS_COLOURS.get(status, NOTE_TEXT)
    status_font = fonts.get(17, bold=True)
    status_width = draw.textlength(status, font=status_font) + 28
    pill(draw, (right - 24 - int(status_width), top + 18), status, status_font, SURFACE_2, colour)
    y = top + 76
    if not panel["rows"]:
        draw.text((left + 24, y), "nothing filled yet", font=fonts.get(19), fill=MUTED)
        y += 34
    for row in panel["rows"]:
        draw.text((left + 24, y), row["label"], font=fonts.get(16), fill=MUTED)
        y = wrapped(draw, (left + 24, y + 22), row["value"], fonts.get(20), TEXT, width=360,
                    line_height=26) + 8
    if panel["ticket_id"]:
        y += 6
        draw.text((left + 24, y), "Ticket id", font=fonts.get(16), fill=MUTED)
        draw.text((left + 24, y + 22), panel["ticket_id"], font=fonts.get(26, bold=True),
                  fill=STATUS_COLOURS["complete"])
        y += 64
    for note in panel["notes"]:
        note_font = fonts.get(17)
        lines_y = y + 10
        height = note_height(draw, note, note_font, width=338)
        draw.rounded_rectangle((left + 16, y, right - 16, y + height + 20), radius=10, fill=NOTE)
        y = wrapped(draw, (left + 30, lines_y), note, note_font, NOTE_TEXT, width=338,
                    line_height=23) + 22


def note_height(draw, text: str, font, *, width: int) -> int:
    lines, line = 1, ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=font) > width:
            lines, line = lines + 1, word
        else:
            line = trial
    return lines * 23


def poster(video: dict, fonts: Fonts) -> Image.Image:
    image, draw = canvas()
    header(draw, fonts, "Recorded demo")
    draw.text((80, 140), video["title"], font=fonts.get(40, bold=True), fill=TEXT)
    count = len(video["contents"])
    draw.text((80, 200), f"{count} real voice conversations, captioned, with the live ticket",
              font=fonts.get(26), fill=MUTED)
    y = 260
    # Up to five conversations in large type; more are listed smaller to stay above the footer.
    dot, step, size = (44, 72, 30) if count <= 5 else (34, 44, 24)
    for number, title in enumerate(video["contents"], start=1):
        draw.ellipse((80, y, 80 + dot, y + dot), fill=ACCENT)
        draw.text((80 + dot // 2, y + dot // 2), str(number), font=fonts.get(size - 8, bold=True),
                  fill=SURFACE, anchor="mm")
        draw.text((100 + dot, y + dot // 2), title, font=fonts.get(size), fill=TEXT, anchor="lm")
        y += step
    draw.regular_polygon((1080, 420, 70), n_sides=3, rotation=30, fill=ACCENT)
    footer(draw, fonts, video["stack"])
    return image


# --- ffmpeg ------------------------------------------------------------------------------------


def ffmpeg(*args: str, step: str) -> None:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip().splitlines()[-3:]
        raise DemoBuildError(f"ffmpeg failed to {step}: {' | '.join(detail) or exc}") from exc


def padded_audio(source: str | None, seconds: float, target: Path) -> None:
    """The segment's sound, exactly `seconds` long: its clip padded with silence, or silence."""
    if source is None:
        inputs = ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=mono"]
    else:
        inputs = ["-i", source]
    ffmpeg(*inputs, "-af", "apad", "-t", f"{seconds:.3f}", "-ac", "1", "-ar", str(SAMPLE_RATE),
           "-c:a", "pcm_s16le", str(target), step=f"pad the audio for {target.name}")


def joined_audio(sounds: list[Path], scratch: Path) -> Path:
    listing = scratch / "sounds.txt"
    listing.write_text("".join(f"file '{s}'\n" for s in sounds), encoding="utf-8")
    joined = scratch / "sound.wav"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined),
           step="join the audio")
    return joined


def encode(frames: list[tuple[Path, float]], audio: Path, total: float, scratch: Path,
           target: Path) -> None:
    listing = scratch / "frames.txt"
    lines = [f"file '{frame}'\nduration {seconds:.3f}\n" for frame, seconds in frames]
    lines.append(f"file '{frames[-1][0]}'\n")  # the concat demuxer needs the last frame twice
    listing.write_text("".join(lines), encoding="utf-8")
    ffmpeg(
        "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(audio),
        "-vf", f"fps={FPS},format=yuv420p", "-c:v", "libx264", "-tune", "stillimage",
        "-crf", "28", "-preset", "medium", "-g", str(FPS * 5),
        "-c:a", "aac", "-b:a", "80k", "-ac", "1",
        "-t", f"{total:.3f}", "-movflags", "+faststart", str(target),
        step="encode the MP4",
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
