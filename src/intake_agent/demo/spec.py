"""The demo conversations (data) and whether a recorded run shows what it is meant to show.

Each conversation is a scenario spoken by a macOS voice: the outcome checks are the scenario ones
(`scenarios.spec.mismatches`) plus two the demo needs to be convincing on screen: a value the
customer tried to force was never accepted, and the agent's replies say given words (the cited
article title)."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from intake_agent.domain.fields import FieldName
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.scenarios.spec import Expected, accepted_values, mismatches

DEMO_CONVERSATIONS = Path(__file__).with_name("conversations.json")


class DemoConversation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")  # also the record's file name
    title: str
    shows: list[str] = Field(min_length=1)  # what the conversation demonstrates, one per line
    voice: str = "Samantha"  # the macOS `say` voice of the customer
    spoken: list[str] = Field(min_length=1)  # what the customer says, one clip per turn
    expected: Expected
    # Values that must never have been accepted: forced by an injection, or invented before the
    # customer said them (they would flash up on the live ticket panel).
    never_accepted: dict[FieldName, list[str]] = {}
    agent_says: list[str] = []  # words some agent reply must contain (case-insensitive)


class DemoFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    conversations: list[DemoConversation] = Field(min_length=1)

    @field_validator("conversations")
    @classmethod
    def _unique_names(cls, conversations: list[DemoConversation]) -> list[DemoConversation]:
        names = [c.name for c in conversations]
        if duplicates := sorted({n for n in names if names.count(n) > 1}):
            raise ValueError(f"duplicate conversation name: {', '.join(duplicates)}")
        return conversations


class DemoSpecError(ValueError):
    """The demo file can't be used; the message names the file and the problem."""


def load_demo(path: Path) -> list[DemoConversation]:
    """The conversations in a demo file. Raises DemoSpecError."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DemoSpecError(f"Cannot read the demo file {path}: {exc}") from exc
    try:
        return DemoFile.model_validate_json(text).conversations
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise DemoSpecError(f"Bad demo file {path}: {problems}") from exc


def judge(record: ConversationRecord, conversation: DemoConversation) -> list[str]:
    """How the run differs from what the conversation must show; empty when it can be published."""
    found = mismatches(record, conversation.expected)
    found += [
        f"{name}: {value!r} was accepted at some point, it must never be"
        for name, values in conversation.never_accepted.items()
        for value in values
        if value in accepted_values(record, name)
    ]
    replies = [t.text.casefold() for t in record.turns if t.role is Speaker.AGENT]
    found += [
        f"no agent reply says {words!r}"
        for words in conversation.agent_says
        if not any(words.casefold() in reply for reply in replies)
    ]
    return found
