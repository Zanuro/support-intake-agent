"""ScriptedChannel: replays a fixed list of customer utterances (tests, demos)."""

from collections.abc import Sequence

from intake_agent.channels.port import ChannelProblem, EndOfInput, Utterance
from intake_agent.domain.record import ChannelKind


class ScriptedChannel:
    def __init__(
        self, utterances: Sequence[str | Utterance], kind: ChannelKind = ChannelKind.TEXT
    ) -> None:
        self._pending = list(utterances)
        self._kind = kind
        self.sent: list[str] = []
        self.languages: list[str | None] = []  # the language each reply was sent in

    @property
    def kind(self) -> ChannelKind:
        return self._kind

    @property
    def models(self) -> dict[str, str]:
        return {}

    async def receive(self) -> Utterance | EndOfInput:
        if not self._pending:
            return EndOfInput()
        next_one = self._pending.pop(0)
        return next_one if isinstance(next_one, Utterance) else Utterance(text=next_one)

    async def send(self, text: str, language: str | None = None) -> None:
        self.sent.append(text)
        self.languages.append(language)

    def take_problems(self) -> list[ChannelProblem]:
        return []
