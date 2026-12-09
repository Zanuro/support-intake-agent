"""The demo conversations (data) and whether a recorded run shows what it is meant to show.

Each conversation is a scenario spoken by a macOS voice: the outcome checks are the scenario ones
(`scenarios.spec.mismatches`) plus two the demo needs to be convincing on screen: a value the
customer tried to force was never accepted, and the agent's replies say given words (the cited
article title). A returning customer (TASK-027) is judged against the earlier conversation's kept
run too: that conversation recalled, its ticket and issue said, the record linked to that ticket."""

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
    # Memory across sessions (TASK-027): the customer of this earlier conversation (by name)
    # coming back. Its runs start from the memory that conversation's kept run left.
    returns_after: str | None = None
    # What the returning customer answers to "the same issue, or something new?" (TASK-070):
    # True links the new ticket to the earlier one; False recalls it but links nothing.
    same_issue: bool = True


class DemoFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    conversations: list[DemoConversation] = Field(min_length=1)

    @field_validator("conversations")
    @classmethod
    def _unique_names(cls, conversations: list[DemoConversation]) -> list[DemoConversation]:
        names = [c.name for c in conversations]
        if duplicates := sorted({n for n in names if names.count(n) > 1}):
            raise ValueError(f"duplicate conversation name: {', '.join(duplicates)}")
        for number, conversation in enumerate(conversations):
            before = names[:number]
            if conversation.returns_after is not None and conversation.returns_after not in before:
                raise ValueError(
                    f"{conversation.name} returns after {conversation.returns_after}, which must "
                    "come before it in the file"
                )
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


def judge(
    record: ConversationRecord,
    conversation: DemoConversation,
    earlier: ConversationRecord | None = None,
) -> list[str]:
    """How the run differs from what the conversation must show; empty when it can be published.
    `earlier`: the kept record of the conversation it `returns_after`."""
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
    if conversation.returns_after is not None:
        found += _return_mismatches(
            record, conversation.returns_after, earlier, same_issue=conversation.same_issue
        )
    return found


def _return_mismatches(
    record: ConversationRecord,
    returns_after: str,
    earlier: ConversationRecord | None,
    *,
    same_issue: bool,
) -> list[str]:
    """The earlier conversation recalled (not a stale note), its ticket said with what it was
    about, the customer's answer read by code, and the record linked to exactly that one (same
    issue) or to nothing (something new)."""
    if earlier is None:
        return [f"no kept run of {returns_after} to compare the recall with"]
    contacts = record.recall.contacts if record.recall is not None else []
    recalled = contacts[0].conversation_id if contacts else "nothing"
    if recalled != earlier.conversation_id:
        return [
            f"recall: recalled {recalled}, expected the earlier conversation "
            f"{earlier.conversation_id}"
        ]
    contact = contacts[0]
    found = []
    said = [t.text for t in record.turns if t.role is Speaker.AGENT]
    ticket = contact.ticket_id or "(none)"
    if not contact.issue or not any(ticket in t and contact.issue in t for t in said):
        found.append(f'recall: no agent turn says ticket {ticket} with "{contact.issue}"')
    same = record.recall.same_issue if record.recall is not None else None
    if same is not same_issue:
        found.append(f"recall.same_issue: {same}, expected {same_issue}")
    related = [earlier.ticket.ticket_id] if same_issue and earlier.ticket is not None else []
    if record.related_ticket_ids != related:
        found.append(f"related_ticket_ids: {record.related_ticket_ids}, expected {related}")
    previous = [earlier.conversation_id] if same_issue else []
    if record.previous_conversation_ids != previous:
        found.append(
            f"previous_conversation_ids: {record.previous_conversation_ids}, expected {previous}"
        )
    return found
