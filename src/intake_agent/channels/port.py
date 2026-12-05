"""Channel port: the session runner never knows whether text came from a keyboard or a test."""

from typing import Protocol

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.record import ChannelKind


class Utterance(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str


class EndOfInput(BaseModel):
    """The customer left: end of input (EOF) or the channel closed."""

    model_config = ConfigDict(frozen=True)


class ChannelClosedError(Exception):
    """Replies can no longer reach the customer (e.g. stdout piped into a reader that quit)."""


class Channel(Protocol):
    @property
    def kind(self) -> ChannelKind: ...

    async def receive(self) -> Utterance | EndOfInput: ...

    async def send(self, text: str) -> None:
        """Raises ChannelClosedError when the customer can no longer be reached."""
        ...
