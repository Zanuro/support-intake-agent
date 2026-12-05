"""IntakeAgent: one customer turn = a bounded loop of model calls and validated tool calls."""

from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel

from intake_agent.agent.prompts import SYSTEM_PROMPT, TOOL_NUDGE
from intake_agent.agent.state_brief import HEADER as STATE_BRIEF_HEADER
from intake_agent.agent.state_brief import render_state_brief
from intake_agent.agent.tools import TOOLS, run_tool
from intake_agent.domain.fields import SPECS_BY_NAME
from intake_agent.domain.record import FieldEvent, Speaker, Turn
from intake_agent.domain.ticket import FieldResult, TicketDraft, missing
from intake_agent.llm import (
    ChatMessage,
    ChatModel,
    ChatModelError,
    ChatModelErrorKind,
    ModelResponse,
    Role,
)

DEFAULT_MAX_LLM_CALLS = 3
MODEL_FAILED_REPLY = "Sorry, I had a technical problem and missed that. Could you say it again?"
# A nudged tool call needs two more calls: the tool call and the reply.
CALLS_NEEDED_AFTER_NUDGE = 2


class ProblemKind(StrEnum):
    MALFORMED_TOOL_CALL = "malformed_tool_call"
    LLM_CALL_CAP_EXCEEDED = "llm_call_cap_exceeded"
    EMPTY_REPLY = "empty_reply"
    LEAKED_STATE_BRIEF = "leaked_state_brief"
    MISSING_TOOL_CALL = "missing_tool_call"


class TurnProblem(BaseModel):
    """Something that went wrong with the model this turn; the runner records it in `errors[]`."""

    kind: ProblemKind | ChatModelErrorKind
    message: str


class TurnOutcome(BaseModel):
    reply: str
    draft: TicketDraft
    field_results: list[FieldResult]
    problems: list[TurnProblem] = []


class IntakeAgent:
    def __init__(self, model: ChatModel, max_llm_calls: int = DEFAULT_MAX_LLM_CALLS) -> None:
        self._model = model
        self._max_llm_calls = max_llm_calls

    @property
    def model_id(self) -> str:
        return self._model.model_id

    @property
    def max_llm_calls(self) -> int:
        return self._max_llm_calls

    async def respond(
        self,
        draft: TicketDraft,
        utterance: str,
        *,
        history: Sequence[Turn] = (),
        field_events: Sequence[FieldEvent] = (),
    ) -> TurnOutcome:
        """Run the tool loop for one customer utterance; never more than `max_llm_calls` calls.

        `history` is the conversation before this utterance; `field_events` feed the state brief.
        """
        turn = _Turn(draft)
        messages = _prompt(draft, utterance, history, field_events)
        for call in range(self._max_llm_calls):
            try:
                response = await self._model.complete(messages, TOOLS)
            except ChatModelError as exc:
                return turn.model_failed(exc)
            if response.tool_calls:
                messages.extend(turn.run_tools(response))
            elif turn.should_nudge(response, calls_left=self._max_llm_calls - call - 1):
                messages.extend(turn.nudge(response))
            else:
                return turn.finish(response.text)
        return turn.fallback(
            ProblemKind.LLM_CALL_CAP_EXCEEDED,
            f"No reply after {self._max_llm_calls} model calls in one turn.",
        )


def _prompt(
    draft: TicketDraft,
    utterance: str,
    history: Sequence[Turn],
    field_events: Sequence[FieldEvent],
) -> list[ChatMessage]:
    """Stable parts first (system prompt, then past turns) so the runtime can reuse its cached
    prefix; the per-turn state brief goes late, right before the customer's message."""
    return [
        ChatMessage(role=Role.SYSTEM, content=SYSTEM_PROMPT),
        *(ChatMessage(role=_ROLES[t.role], content=t.text) for t in history),
        ChatMessage(role=Role.SYSTEM, content=render_state_brief(draft, field_events)),
        ChatMessage(role=Role.USER, content=utterance),
    ]


_ROLES = {Speaker.CUSTOMER: Role.USER, Speaker.AGENT: Role.ASSISTANT}


class _Turn:
    """Accumulates what happened during one turn's tool loop."""

    def __init__(self, draft: TicketDraft) -> None:
        self.draft = draft
        self.field_results: list[FieldResult] = []
        self.problems: list[TurnProblem] = []
        self.called_tools = False
        self.nudged = False

    def should_nudge(self, response: ModelResponse, calls_left: int) -> bool:
        """A first prose-only answer while required fields are missing may be a skipped call."""
        return (
            not self.nudged
            and not self.called_tools
            and calls_left >= CALLS_NEEDED_AFTER_NUDGE
            and bool(missing(self.draft))
            and bool(response.text.strip())
            and STATE_BRIEF_HEADER not in response.text
        )

    def nudge(self, response: ModelResponse) -> list[ChatMessage]:
        self.nudged = True
        return [
            ChatMessage(role=Role.ASSISTANT, content=response.text),
            ChatMessage(role=Role.SYSTEM, content=TOOL_NUDGE),
        ]

    def finish(self, text: str) -> TurnOutcome:
        if STATE_BRIEF_HEADER in text:  # internal state must not reach the customer
            return self.fallback(
                ProblemKind.LEAKED_STATE_BRIEF, "Model repeated the state brief as its reply."
            )
        if not text.strip():
            return self.fallback(ProblemKind.EMPTY_REPLY, "Model returned an empty reply.")
        return self.outcome(text.strip())

    def run_tools(self, response: ModelResponse) -> list[ChatMessage]:
        if self.nudged and not self.called_tools:
            self.problem(ProblemKind.MISSING_TOOL_CALL, "Model answered in prose before the nudge.")
        self.called_tools = True
        messages = [ChatMessage(role=Role.ASSISTANT, tool_calls=response.tool_calls)]
        for call in response.tool_calls:
            tool = run_tool(call, self.draft)
            self.draft = tool.draft
            self.field_results.extend(tool.field_results)
            if tool.error is not None:
                self.problem(ProblemKind.MALFORMED_TOOL_CALL, tool.error)
            messages.append(ChatMessage(role=Role.TOOL, content=tool.content, tool_name=call.name))
        return messages

    def problem(self, kind: ProblemKind | ChatModelErrorKind, message: str) -> None:
        self.problems.append(TurnProblem(kind=kind, message=message))

    def model_failed(self, error: ChatModelError) -> TurnOutcome:
        """Values accepted earlier this turn stay; with nothing processed, ask to repeat."""
        if self.field_results:
            return self.fallback(error.kind, str(error))
        self.problem(error.kind, str(error))
        return self.outcome(MODEL_FAILED_REPLY)

    def fallback(self, kind: ProblemKind | ChatModelErrorKind, message: str) -> TurnOutcome:
        self.problem(kind, message)
        return self.outcome(_fallback_reply(self.draft, self.field_results))

    def outcome(self, reply: str) -> TurnOutcome:
        return TurnOutcome(
            reply=reply, draft=self.draft, field_results=self.field_results, problems=self.problems
        )


def _fallback_reply(draft: TicketDraft, results: list[FieldResult]) -> str:
    """Reply built from state alone, used when the model gives nothing usable."""
    hint = next((r.hint for r in reversed(results) if r.hint), None)
    still_missing = missing(draft)
    if not still_missing:
        return "Thanks, I have everything I need."
    ask = f"Sorry, I didn't quite get that. {SPECS_BY_NAME[still_missing[0]].question}"
    return f"{ask} {hint}" if hint else ask
