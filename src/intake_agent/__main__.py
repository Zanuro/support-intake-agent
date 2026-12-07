"""The terminal entry point: text chat (`make chat`) or push-to-talk voice (`make voice`,
`python -m intake_agent --voice`)."""

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from intake_agent.audio import AudioError
from intake_agent.config import Settings
from intake_agent.domain.record import ConversationRecord
from intake_agent.factory import (
    StartupError,
    make_text_channel,
    open_session_runner,
    open_voice_channel,
)
from intake_agent.knowledge import KnowledgeBaseError
from intake_agent.llm import BadModelResponseError, ChatModelError, ChatModelTimeoutError
from intake_agent.memory import MemorySettingsError
from intake_agent.session import InvalidDraftError
from intake_agent.speech import SpeechError

EXIT_NOT_SAVED = 1
EXIT_STARTUP_ERROR = 2
EXIT_INTERRUPTED = 130  # shell convention for Ctrl-C


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Invalid configuration: {_describe(exc)}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    logging.basicConfig(
        level=settings.log_level, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s"
    )
    try:
        resume = None
        if args.resume is not None:
            try:
                resume = ConversationRecord.model_validate_json(args.resume.read_bytes())
            except (OSError, ValidationError):
                print("Choose a readable conversation JSON file.", file=sys.stderr)
                return EXIT_STARTUP_ERROR
        record, saved_to = asyncio.run(_converse(settings, voice=args.voice, resume=resume))
    except InvalidDraftError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_STARTUP_ERROR
    except StartupError as exc:
        print(f"Cannot start: {_startup_problem(exc.cause, settings)}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    except KeyboardInterrupt:  # the runner already closed the record as abandoned and saved it
        return EXIT_INTERRUPTED
    return _report(record, saved_to, settings)


def _report(record: ConversationRecord, saved_to: str | None, settings: Settings) -> int:
    """Say where the record is; if no store took it, hand it over on stderr so it isn't lost."""
    if saved_to is None:
        print(
            f"Could not save the conversation record to {settings.data_dir} or "
            f"{settings.fallback_data_dir}; here it is, so it is not lost:",
            file=sys.stderr,
        )
        print(record.model_dump_json(indent=2), file=sys.stderr)
    try:
        if saved_to is not None:
            print(f"(conversation {record.conversation_id}; saved to {saved_to})")
        sys.stdout.flush()
    except BrokenPipeError:  # stdout piped into a reader that quit (e.g. `| head -1`)
        _silence_stdout()
    return EXIT_NOT_SAVED if saved_to is None else 0


def _silence_stdout() -> None:
    """Point stdout at /dev/null so the interpreter's exit flush can't fail on a closed pipe."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m intake_agent", description=__doc__)
    parser.add_argument(
        "--voice", action="store_true", help="talk instead of typing (push-to-talk)"
    )
    parser.add_argument(
        "--resume", type=Path, help="continue an unfinished local conversation JSON file"
    )
    return parser.parse_args(argv)


async def _converse(
    settings: Settings, *, voice: bool, resume: ConversationRecord | None = None
) -> tuple[ConversationRecord, str | None]:
    """Voice checks its audio and speech models first: a missing microphone fails fast. Voice on
    Ollama also warms the chat model up before the greeting (TASK-032)."""
    channel = await open_voice_channel(settings) if voice else make_text_channel()
    warm_up = voice and settings.llm_provider == "ollama"  # a hosted model has nothing to load
    async with open_session_runner(settings, warm_up=warm_up) as runner:
        record = await runner.run(channel, resume=resume)
        return record, runner.saved_to


def _startup_problem(
    error: ChatModelError | SpeechError | AudioError | KnowledgeBaseError | MemorySettingsError,
    settings: Settings,
) -> str:
    """What went wrong at startup and the exact fix (PRD error matrix: never a stack trace)."""
    if isinstance(error, (KnowledgeBaseError, MemorySettingsError)):  # names the setting
        return str(error)
    if isinstance(error, AudioError):
        return f"{error} Voice needs a microphone and a speaker; use `make chat` to type instead."
    if isinstance(error, SpeechError):
        return f"{error} (Or use `make chat` to type instead.)"
    if settings.llm_provider == "openai_compatible":
        return _hosted_startup_problem(error, settings)
    host = settings.ollama_host
    if isinstance(error, ChatModelTimeoutError):
        return (
            f"Ollama at {host} did not answer within {settings.llm_timeout_s:g} s. Fix: check it "
            "with `ollama ps` and restart it with `ollama serve`, or raise INTAKE_LLM_TIMEOUT_S "
            "on a slow machine."
        )
    if isinstance(error, BadModelResponseError):
        return (
            f"{error} (INTAKE_OLLAMA_HOST={host}). Fix: restart it with `ollama serve` and check "
            "its log."
        )
    return f"{error} (INTAKE_OLLAMA_HOST={host})"  # unreachable / not pulled: names its fix


def _hosted_startup_problem(error: ChatModelError, settings: Settings) -> str:
    """The hosted endpoint's errors already name their fix (key, model); never the key itself."""
    base_url = settings.llm_base_url
    if isinstance(error, ChatModelTimeoutError):
        return (
            f"{base_url} did not answer within {settings.llm_timeout_s:g} s. Fix: check the "
            "network and INTAKE_LLM_BASE_URL, or raise INTAKE_LLM_TIMEOUT_S."
        )
    return f"{error} (INTAKE_LLM_BASE_URL={base_url})"


def _describe(exc: ValidationError) -> str:
    """Name the env variable for each invalid setting, e.g. `INTAKE_USE_FAKES: ...`."""
    return "; ".join(
        f"INTAKE_{'_'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
        for err in exc.errors()
    )


if __name__ == "__main__":
    sys.exit(main())
