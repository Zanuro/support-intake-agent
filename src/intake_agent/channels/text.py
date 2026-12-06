"""TextChannel: the customer types in the terminal (stdin) and reads replies (stdout)."""

import asyncio
import threading
from typing import TextIO

from intake_agent.channels.port import ChannelClosedError, ChannelProblem, EndOfInput, Utterance
from intake_agent.domain.record import ChannelKind

CUSTOMER_PROMPT = "you> "
AGENT_PREFIX = "agent> "


class TextChannel:
    def __init__(self, input_stream: TextIO, output_stream: TextIO) -> None:
        self._input = input_stream
        self._output = output_stream

    @property
    def kind(self) -> ChannelKind:
        return ChannelKind.TEXT

    @property
    def models(self) -> dict[str, str]:
        return {}

    async def receive(self) -> Utterance | EndOfInput:
        """Next non-blank line; EOF (Ctrl-D, end of a pipe) means the customer left."""
        while True:
            self._write(CUSTOMER_PROMPT)
            line = await read_line(self._input)
            if not line:
                self._write("\n")
                return EndOfInput()
            if not self._input.isatty():  # piped input isn't echoed by a terminal
                self._write(line if line.endswith("\n") else f"{line}\n")
            if text := line.strip():
                return Utterance(text=text)

    async def send(self, text: str, language: str | None = None) -> None:
        self._write(f"{AGENT_PREFIX}{text}\n")

    def take_problems(self) -> list[ChannelProblem]:
        return []  # typing in a terminal has nothing to recover from

    def _write(self, text: str) -> None:
        try:
            self._output.write(text)
            self._output.flush()
        except (BrokenPipeError, ValueError) as exc:  # ValueError: the stream was closed
            raise ChannelClosedError(f"the output is closed ({type(exc).__name__})") from exc


async def read_line(stream: TextIO) -> str:
    """Read one line without blocking the event loop.

    A daemon thread (not `asyncio.to_thread`) so that Ctrl-C at the prompt can end the program:
    a worker-pool thread stuck in `readline` would keep the process alive at shutdown.
    """
    loop = asyncio.get_running_loop()
    line: asyncio.Future[str] = loop.create_future()

    def read() -> None:
        try:
            text = stream.readline()
        except (OSError, ValueError):  # unreadable input: treated like end of input
            text = ""
        try:
            loop.call_soon_threadsafe(_resolve, line, text)
        except RuntimeError:  # loop already closed (program exiting): nobody is waiting
            return

    threading.Thread(target=read, name="text-channel-reader", daemon=True).start()
    return await line


def _resolve(future: asyncio.Future[str], text: str) -> None:
    if not future.done():
        future.set_result(text)
