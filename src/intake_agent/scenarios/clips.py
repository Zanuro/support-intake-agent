"""The customer's voice for voice scenarios: each line spoken into a WAV clip by macOS `say`.

`say` writes 16 kHz 16-bit mono WAV directly (`--data-format=LEI16@16000`), the format the
file-driven voice channel reads, so no converter is needed. Linux and Docker have no `say`.
"""

import asyncio
import shutil
from collections.abc import Sequence
from pathlib import Path


class ClipToolUnavailableError(Exception):
    """The text-to-speech tool that makes the clips isn't installed; the message says so."""


class ClipGenerationError(Exception):
    """The tool failed on a line (e.g. an unknown voice); the message names the line."""


SAY_VOICE = "Samantha"  # a US English voice present on every recent macOS


async def say_clips(
    lines: Sequence[str], folder: Path, *, say_command: str = "say", voice: str = SAY_VOICE
) -> list[Path]:
    """`01.wav`, `02.wav`, … in `folder`, one per line, in order, spoken by `voice`."""
    if shutil.which(say_command) is None:
        raise ClipToolUnavailableError(
            f"voice scenarios need macOS `say` to speak the customer's lines ({say_command!r} "
            "not found; Linux and Docker have none)"
        )
    clips = []
    for number, line in enumerate(lines, start=1):
        clip = folder / f"{number:02d}.wav"
        await _say(say_command, voice, line, clip, number)
        clips.append(clip)
    return clips


async def _say(say_command: str, voice: str, line: str, clip: Path, number: int) -> None:
    process = await asyncio.create_subprocess_exec(
        say_command,
        "-v",
        voice,
        "-o",
        str(clip),
        "--file-format=WAVE",
        "--data-format=LEI16@16000",
        line,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    if process.returncode != 0:
        detail = stderr.decode(errors="replace").strip() or f"exit code {process.returncode}"
        raise ClipGenerationError(f"`{say_command}` could not speak line {number}: {detail}")
