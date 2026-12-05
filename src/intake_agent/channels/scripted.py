"""ScriptedChannel: replays a fixed list of customer utterances (tests, demos)."""

from collections.abc import Sequence

from intake_agent.channels.port import EndOfInput, Utterance
from intake_agent.domain.record import ChannelKind


class ScriptedChannel:
    def __init__(self, utterances: Sequence[str], kind: ChannelKind = ChannelKind.TEXT) -> None:
        self._pending = list(utterances)
        self._kind = kind
        self.sent: list[str] = []

    @property
    def kind(self) -> ChannelKind:
        return self._kind

    async def receive(self) -> Utterance | EndOfInput:
        if not self._pending:
            return EndOfInput()
        return Utterance(text=self._pending.pop(0))

    async def send(self, text: str) -> None:
        self.sent.append(text)
