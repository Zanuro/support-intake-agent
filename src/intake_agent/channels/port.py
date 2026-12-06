"""Channel port: the session runner never knows whether text came from a keyboard or a test."""

from typing import Protocol

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.record import ChannelKind, ErrorStage, SttInfo


class Utterance(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    stt: SttInfo | None = None  # how it was heard, when it was spoken


class EndOfInput(BaseModel):
    """The customer left: end of input (EOF) or the channel closed."""

    model_config = ConfigDict(frozen=True)


class ChannelProblem(BaseModel):
    """Something that went wrong inside the channel (e.g. speech not understood, playback failed)
    and that it recovered from; the runner records it in `errors[]`."""

    model_config = ConfigDict(frozen=True)

    stage: ErrorStage
    kind: str
    message: str
    # True: a component failed (logged as a warning); False: an ordinary recovery, such as
    # asking the customer to repeat (logged at info).
    failure: bool = True


class ChannelClosedError(Exception):
    """Replies can no longer reach the customer (e.g. stdout piped into a reader that quit)."""


class Channel(Protocol):
    @property
    def kind(self) -> ChannelKind: ...

    @property
    def models(self) -> dict[str, str]:
        """Models the channel itself uses (e.g. speech), recorded in `metadata.models`."""
        ...

    async def receive(self) -> Utterance | EndOfInput: ...

    async def send(self, text: str, language: str | None = None) -> None:
        """Deliver a reply written in `language` (the conversation language; None: unchanged).
        Raises ChannelClosedError when the customer can no longer be reached."""
        ...

    def take_problems(self) -> list[ChannelProblem]:
        """Problems since the last call (then forgotten): the runner asks after every receive and
        send."""
        ...
