"""`make demo`: record the demo conversations by voice on the local stack and build /demo.

    python -m intake_agent.demo --work build/demo --site public/demo
    python -m intake_agent.demo --work build/demo --site public/demo --only happy_path
    python -m intake_agent.demo --work build/demo --site public/demo --no-record   # page only

Each conversation is recorded again (up to --attempts) until a run shows what it is meant to show;
the kept run goes to `<work>/<name>/accepted.json`. A returning customer (`returns_after`,
TASK-027) starts every attempt from the memory the earlier conversation's kept run left, and
redoing that earlier conversation (`--only`) redoes the returning one too. Then every
conversation's kept run becomes the video timeline (`<work>/timeline.json`, drawn by
`scripts/make_demo.py`), the committed records (`<site>/records/<name>.json`, copied byte for
byte) and the page (`<site>/index.html`).

Exit 0 when done, 1 when a conversation never showed its outcome (nothing published for it),
2 for a missing tool or model, a non-local model, or a bad option.
"""

import argparse
import asyncio
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.demo.page import PageEntry, render_page, stack_line
from intake_agent.demo.recorder import (
    Accepted,
    HeldRun,
    Hold,
    NotRecordedError,
    record_until_shown,
    voice_hold,
)
from intake_agent.demo.spec import DEMO_CONVERSATIONS, DemoConversation, DemoSpecError, load_demo
from intake_agent.demo.timeline import UnpairedAudioError, Video, conversation_segments
from intake_agent.factory import StartupError
from intake_agent.scenarios.clips import ClipToolUnavailableError
from intake_agent.speech import InvalidAudioError
from intake_agent.speech.audio import read_wav

EXIT_NOT_RECORDED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130
VIDEO_TITLE = "Nimbus Gear support intake: recorded demo"
TOOLS = {
    "say": "macOS `say` (speaks the customer's lines; Linux and Docker have none)",
    "ffmpeg": "ffmpeg (builds the video; `brew install ffmpeg`)",
}


class MissingRunError(Exception):
    """A conversation has no kept run to publish; the message names it and the fix."""


def main(
    argv: Sequence[str] | None = None,
    *,
    find_tool: Callable[[str], str | None] = shutil.which,
    hold_for: Callable[[Settings], Hold] = voice_hold,
) -> int:
    args = _parse(argv)
    try:
        settings = Settings()
        everything = load_demo(args.spec)
        picked = chosen(everything, args.only)
    except ValidationError as exc:
        return _fail(f"Invalid configuration: {exc}", EXIT_USAGE)
    except DemoSpecError as exc:
        return _fail(str(exc), EXIT_USAGE)
    if problem := _not_local(settings) or _missing_tools(find_tool):
        return _fail(f"Cannot record the demo: {problem}", EXIT_USAGE)
    try:
        if not args.no_record:
            asyncio.run(_record(picked, args, hold_for(settings)))
        assemble(everything, work=args.work, site=args.site)
    except (StartupError, ClipToolUnavailableError) as exc:
        cause = exc.cause if isinstance(exc, StartupError) else exc
        return _fail(
            f"Cannot record the demo: local model runtime unavailable — {cause}", EXIT_USAGE
        )
    except (NotRecordedError, MissingRunError) as exc:
        return _fail(f"Demo not built: {exc}", EXIT_NOT_RECORDED)
    except OSError as exc:  # the work or site folder can't be written
        return _fail(f"Demo not built: cannot write {exc.filename}: {exc.strerror}", 1)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    print(f"Demo page and records in {args.site}; video timeline in {args.work / 'timeline.json'}")
    return 0


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m intake_agent.demo", description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="clips, replies, kept runs")
    parser.add_argument("--site", type=Path, required=True, help="the published demo folder")
    parser.add_argument("--spec", type=Path, default=DEMO_CONVERSATIONS, help="demo file (JSON)")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="record only these again")
    parser.add_argument("--attempts", type=int, default=4, help="runs per conversation at most")
    parser.add_argument(
        "--no-record", action="store_true", help="rebuild timeline, records and page from kept runs"
    )
    args = parser.parse_args(argv)
    if args.attempts < 1:
        parser.error("--attempts must be at least 1")
    return args


def chosen(
    conversations: list[DemoConversation], names: list[str] | None
) -> list[DemoConversation]:
    """The conversations to record, in file order: all, or the named ones plus every one that
    returns after a named one (its recall names the earlier run's ticket). Raises DemoSpecError."""
    if not names:
        return conversations
    known = [c.name for c in conversations]
    if unknown := [n for n in names if n not in known]:
        raise DemoSpecError(
            f"Unknown demo conversation: {', '.join(unknown)} (known: {', '.join(known)})"
        )
    picked = set(names)
    for conversation in conversations:  # file order: an earlier one is always decided first
        if conversation.returns_after in picked:
            picked.add(conversation.name)
    return [c for c in conversations if c.name in picked]


def _not_local(settings: Settings) -> str | None:
    """The demo shows the local open-source stack, never a hosted model or the offline Fakes."""
    if settings.use_fakes:
        return "the demo needs the real local models: set INTAKE_USE_FAKES=false (`make demo` does)"
    if settings.llm_provider != "ollama":
        return (
            "the demo is recorded on the local open-source stack (Ollama); unset "
            f"INTAKE_LLM_PROVIDER (it is {settings.llm_provider!r})"
        )
    return None


def _missing_tools(find_tool: Callable[[str], str | None]) -> str | None:
    missing = [about for tool, about in TOOLS.items() if find_tool(tool) is None]
    return f"not installed: {'; '.join(missing)}" if missing else None


async def _record(
    conversations: list[DemoConversation], args: argparse.Namespace, hold: Hold
) -> None:
    kept: dict[str, Accepted] = {}
    for conversation in conversations:
        folder = args.work / conversation.name
        earlier = await asyncio.to_thread(_earlier_run, conversation, kept, args.work)
        accepted = await record_until_shown(
            conversation,
            folder,
            attempts=args.attempts,
            hold=hold,
            report=lambda line: print(line, flush=True),
            earlier=earlier,
        )
        await asyncio.to_thread(_write, folder / "accepted.json", accepted.model_dump_json())
        kept[conversation.name] = accepted


def _earlier_run(
    conversation: DemoConversation, kept: dict[str, Accepted], work: Path
) -> HeldRun | None:
    """The kept run of the conversation this one returns after: recorded just now, else on disk.
    Raises MissingRunError when there is none, or it has no memory folder to start from."""
    name = conversation.returns_after
    if name is None:
        return None
    run = (kept[name] if name in kept else _kept(name, work)).run
    if run.memory_dir is None or not run.memory_dir.is_dir():
        raise MissingRunError(
            f"{conversation.name} returns after {name}, whose kept run has no memory folder "
            f"to start from: record both with `make demo ONLY={name}`"
        )
    return run


def assemble(conversations: Sequence[DemoConversation], *, work: Path, site: Path) -> None:
    """Every conversation's kept run → `<work>/timeline.json`, `<site>/records/`, the page.
    Raises MissingRunError when one has no usable kept run."""
    kept = [_kept(conversation.name, work) for conversation in conversations]
    segments = []
    for number, (conversation, accepted) in enumerate(zip(conversations, kept, strict=True), 1):
        try:
            durations = {b.audio: read_wav(b.audio).duration_s for b in accepted.beats}
            segments += conversation_segments(
                accepted.beats,
                durations,
                title=conversation.title,
                shows=conversation.shows,
                label=f"{number} / {len(conversations)}",
                name=conversation.name,
            )
        except (InvalidAudioError, UnpairedAudioError) as exc:
            raise MissingRunError(f"{conversation.name}: the kept run's audio: {exc}") from exc
    models = kept[0].run.record.metadata.models
    video = Video(
        title=VIDEO_TITLE,
        contents=[c.title for c in conversations],
        stack=stack_line(models),
        segments=segments,
    )
    _write(work / "timeline.json", video.model_dump_json(indent=1))
    for conversation, accepted in zip(conversations, kept, strict=True):
        target = site / "records" / f"{conversation.name}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(accepted.run.record_path, target)
    entries = [
        PageEntry(conversation=c, record=a.run.record, attempt=a.attempt)
        for c, a in zip(conversations, kept, strict=True)
    ]
    _write(site / "index.html", render_page(entries))


def _kept(name: str, work: Path) -> Accepted:
    path = work / name / "accepted.json"
    try:
        return Accepted.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise MissingRunError(
            f"{name} has no kept run in {path.parent}: record it with "
            f"`make demo ONLY={name}` (or `make demo` for all)"
        ) from exc
    except (OSError, ValidationError) as exc:
        raise MissingRunError(f"{name}: unreadable kept run {path}: {exc}") from exc


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fail(message: str, code: int) -> int:
    print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
