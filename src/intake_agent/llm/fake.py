"""Fake ChatModel: deterministic stand-in for tests and offline runs (no model runtime).

With a script it returns the scripted responses in order. Without one (or once the script is used
up) it plays a simple intake assistant that asks for one field at a time: it proposes the
customer's whole message as the first field the latest state brief lists as missing via
`update_ticket`, then phrases its reply from the tool result (re-ask with the hint, or ask for the
next missing field), so `make chat` works offline. Once the state brief says the ticket is being
confirmed, it calls `submit_ticket` (code decides whether the message was a clear yes) or, for a
message with digits, proposes it as a corrected order number. A message ending in "?" is searched
with `search_knowledge_base`, and the reply quotes the first sentence of the top passage with its
article title, then asks for the field again. It keeps nothing between requests, so a fresh
instance per turn (one web request = one turn) holds the same conversation. A scripted
`update_ticket` call can carry several fields at once.
"""

import json
import re
from collections.abc import Sequence

from pydantic import BaseModel, JsonValue, ValidationError

from intake_agent.llm.port import (
    ChatMessage,
    ChatModelError,
    ModelResponse,
    Role,
    ToolCall,
    ToolSpec,
)

UPDATE_TICKET_TOOL = "update_ticket"
SUBMIT_TICKET_TOOL = "submit_ticket"
SEARCH_TOOL = "search_knowledge_base"
NOTHING_FOUND = "Sorry, I don't have information on that; the support team will follow up."
CONFIRMING_PHASE = "- Phase: confirming"  # how the state brief says the ticket was read back
MISSING_LINE = "- Still missing (required): "  # how the state brief lists the missing fields
STATE_BRIEF_TAG = "<ticket_state>"
_ORDER_NUMBER = re.compile(r"(ng[\s-]*)?\d[\d\s-]*", re.IGNORECASE)
FIRST_FIELD = "order_number"
# How this Fake asks for each field (a real model phrases its own questions from the prompt).
QUESTIONS = {
    "order_number": "What's your order number? It looks like NG-123456.",
    "description": "What went wrong with your order?",
    "category": "What kind of problem is it: shipping delay, damaged item, wrong item, "
    "return or refund, billing, account, or other?",
    "urgency": "How urgent is it: low, medium, high or critical?",
}
DONE = "Thanks, I have everything I need."
MAX_OFFLINE_KEY_POINTS = 6
CONFIRM_AGAIN = "Is the ticket as I read it correct? Please say yes, or tell me what to change."


class _Rejection(BaseModel):
    field: str
    value: str
    hint: str


class _ToolResult(BaseModel):
    """The parts of an `update_ticket` result this Fake reads to phrase its reply."""

    accepted: dict[str, str] = {}
    rejected: list[_Rejection] = []
    missing: list[str] = []
    error: str | None = None
    submitted: bool | None = None


class _Found(BaseModel):
    title: str
    text: str


class _SearchResult(BaseModel):
    """The parts of a `search_knowledge_base` result this Fake reads."""

    passages: list[_Found] = []


class FakeChatModel:
    """Returns scripted responses in order (a scripted `ChatModelError` is raised instead) and
    records every request it receives."""

    model_id = "fake-scripted"

    def __init__(
        self,
        script: Sequence[ModelResponse | ChatModelError] = (),
        summaries: Sequence[str | ModelResponse | ChatModelError] = (),
    ) -> None:
        self._script = list(script)
        self._summaries = list(summaries)
        self.requests: list[list[ChatMessage]] = []
        self.tools_seen: list[list[ToolSpec]] = []  # the tool list sent with each request
        self.json_requests: list[tuple[list[ChatMessage], dict[str, JsonValue]]] = []

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        self.requests.append(list(messages))
        self.tools_seen.append(list(tools))
        if self._script:
            scripted = self._script.pop(0)
            if isinstance(scripted, ChatModelError):
                raise scripted
            return scripted
        return self._default_response(messages)

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> ModelResponse:
        """Returns the scripted summaries in order (a scripted `ChatModelError` is raised), then
        a summary made of the ticket-detail lines ("- ...") of the conversation it is sent."""
        self.json_requests.append((list(messages), schema))
        if not self._summaries:
            return ModelResponse(text=_offline_summary(messages[-1].content))
        scripted = self._summaries.pop(0)
        if isinstance(scripted, ChatModelError):
            raise scripted
        return scripted if isinstance(scripted, ModelResponse) else ModelResponse(text=scripted)

    def _default_response(self, messages: Sequence[ChatMessage]) -> ModelResponse:
        last = messages[-1]
        brief = _latest_brief(messages)
        confirming = CONFIRMING_PHASE in brief
        if last.role is Role.USER and last.content.strip().endswith("?"):
            return ModelResponse(
                tool_calls=[ToolCall(name=SEARCH_TOOL, arguments={"query": last.content})]
            )
        if last.role is Role.TOOL and last.tool_name == SEARCH_TOOL:
            return ModelResponse(text=_answer(last.content, _asking(brief), confirming))
        if last.role is Role.USER and confirming:
            return ModelResponse(tool_calls=[_confirming_call(last.content)])
        if last.role is Role.USER:
            call = ToolCall(name=UPDATE_TICKET_TOOL, arguments={_asking(brief): last.content})
            return ModelResponse(tool_calls=[call])
        if last.role is Role.TOOL:
            return ModelResponse(text=_reply_to(last.content, asking=_asking(brief)))
        return ModelResponse(text=_question(_asking(brief)))


def _answer(tool_content: str, asking: str, confirming: bool) -> str:
    """The top passage's first sentence and title, then the field question (while confirming,
    code reads the ticket back after the answer instead)."""
    try:
        passages = _SearchResult.model_validate_json(tool_content).passages
    except ValidationError:
        passages = []
    if passages:
        first = passages[0].text.split(". ")[0].rstrip(".")
        answer = f'From our "{passages[0].title}" article: {first}.'
    else:
        answer = NOTHING_FOUND
    return answer if confirming else f"{answer} {_question(asking)}"


def _reply_to(tool_content: str, asking: str) -> str:
    try:
        result = _ToolResult.model_validate_json(tool_content)
    except ValidationError:
        result = _ToolResult(error="unreadable tool result")
    if result.error is not None:
        return f"Sorry, I couldn't process that. {_question(asking)}"
    if result.submitted is False:  # e.g. not a clear yes: ask again in customer words
        return CONFIRM_AGAIN
    if result.rejected:
        rejection = result.rejected[0]
        return f"Sorry, {rejection.value} doesn't work. {rejection.hint}"
    if not result.missing:
        return DONE
    return f"Thanks, noted. {_question(result.missing[0])}"


def _latest_brief(messages: Sequence[ChatMessage]) -> str:
    """The latest state brief (a system message); empty when the request has none."""
    briefs = [m.content for m in messages if m.role is Role.SYSTEM and STATE_BRIEF_TAG in m.content]
    return briefs[-1] if briefs else ""


def _asking(brief: str) -> str:
    """The field to ask for: the first one the state brief lists as missing (the order number
    when there is no brief, or nothing is missing)."""
    for line in brief.splitlines():
        if line.startswith(MISSING_LINE):
            first = line.removeprefix(MISSING_LINE).split(",")[0].strip()
            return first if first and first != "none" else FIRST_FIELD
    return FIRST_FIELD


def _confirming_call(text: str) -> ToolCall:
    number = _ORDER_NUMBER.search(text)  # "actually it's NG-654321"
    if number is not None:
        return ToolCall(name=UPDATE_TICKET_TOOL, arguments={FIRST_FIELD: number.group().strip()})
    return ToolCall(name=SUBMIT_TICKET_TOOL, arguments={})


def _question(field: str) -> str:
    return QUESTIONS.get(field, f"Could you tell me your {field.replace('_', ' ')}?")


def _offline_summary(conversation: str) -> str:
    """A deterministic summary that repeats what it was sent, so it invents nothing."""
    lines = conversation.splitlines()
    details = [line.removeprefix("- ") for line in lines if line.startswith("- ")]
    outcome = lines[0] if lines else "Outcome unknown"
    return json.dumps(
        {
            "summary": f"Offline summary (fake model). {outcome}.",
            "key_points": details[:MAX_OFFLINE_KEY_POINTS] or ["No ticket details were given."],
            "customer_goal": "Not judged offline: see the ticket details.",
            "next_action": "Review the ticket details in this record.",
        }
    )
