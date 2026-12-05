"""Text chat in the terminal: `make chat` / `python -m intake_agent`."""

import asyncio
import sys

from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.factory import StartupError, build_session_runner, make_text_channel

EXIT_STARTUP_ERROR = 2
EXIT_INTERRUPTED = 130  # shell convention for Ctrl-C


def main() -> int:
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Invalid configuration: {_describe(exc)}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    try:
        runner = build_session_runner(settings)
    except StartupError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    try:
        record = asyncio.run(runner.run(make_text_channel()))
    except KeyboardInterrupt:  # the runner already closed the record as abandoned and saved it
        return EXIT_INTERRUPTED
    print(f"(conversation {record.conversation_id}; records are kept under {settings.data_dir})")
    return 0


def _describe(exc: ValidationError) -> str:
    """Name the env variable for each invalid setting, e.g. `INTAKE_USE_FAKES: ...`."""
    return "; ".join(
        f"INTAKE_{'_'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
        for err in exc.errors()
    )


if __name__ == "__main__":
    sys.exit(main())
