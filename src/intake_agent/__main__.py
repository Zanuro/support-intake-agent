"""Text chat in the terminal: `make chat` / `python -m intake_agent`."""

import asyncio
import sys

from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.domain.record import ConversationRecord
from intake_agent.factory import StartupError, make_text_channel, open_session_runner

EXIT_STARTUP_ERROR = 2
EXIT_INTERRUPTED = 130  # shell convention for Ctrl-C


def main() -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Invalid configuration: {_describe(exc)}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    try:
        record = asyncio.run(_chat(settings))
    except StartupError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    except KeyboardInterrupt:  # the runner already closed the record as abandoned and saved it
        return EXIT_INTERRUPTED
    print(f"(conversation {record.conversation_id}; records are kept under {settings.data_dir})")
    return 0


async def _chat(settings: Settings) -> ConversationRecord:
    async with open_session_runner(settings) as runner:
        return await runner.run(make_text_channel())


def _describe(exc: ValidationError) -> str:
    """Name the env variable for each invalid setting, e.g. `INTAKE_USE_FAKES: ...`."""
    return "; ".join(
        f"INTAKE_{'_'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
        for err in exc.errors()
    )


if __name__ == "__main__":
    sys.exit(main())
