"""IntakeAgent: one customer turn = a bounded loop of model calls and validated tool calls."""

from enum import StrEnum

from pydantic import BaseModel

from intake_agent.agent.prompts import SYSTEM_PROMPT
from intake_agent.agent.tools import TOOLS, run_tool
from intake_agent.domain.ticket import FieldResult, TicketDraft, missing
from intake_agent.llm import ChatMessage, ChatModel, ModelResponse, Role

DEFAULT_MAX_LLM_CALLS = 3


class ProblemKind(StrEnum):
    MALFORMED_TOOL_CALL = "malformed_tool_call"
    LLM_CALL_CAP_EXCEEDED = "llm_call_cap_exceeded"
    EMPTY_REPLY = "empty_reply"


class TurnProblem(BaseModel):
    """Something that went wrong with the model this turn; the runner records it in `errors[]`."""

    kind: ProblemKind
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

    async def respond(self, draft: TicketDraft, utterance: str) -> TurnOutcome:
        """Run the tool loop for one customer utterance; never more than `max_llm_calls` calls."""
        turn = _Turn(draft)
        messages = [
            ChatMessage(role=Role.SYSTEM, content=SYSTEM_PROMPT),
            ChatMessage(role=Role.USER, content=utterance),
        ]
        for _ in range(self._max_llm_calls):
            response = await self._model.complete(messages, TOOLS)
            if response.tool_calls:
                messages.extend(turn.run_tools(response))
            elif response.text.strip():
                return turn.outcome(response.text.strip())
            else:
                return turn.fallback(ProblemKind.EMPTY_REPLY, "Model returned an empty reply.")
        return turn.fallback(
            ProblemKind.LLM_CALL_CAP_EXCEEDED,
            f"No reply after {self._max_llm_calls} model calls in one turn.",
        )


class _Turn:
    """Accumulates what happened during one turn's tool loop."""

    def __init__(self, draft: TicketDraft) -> None:
        self.draft = draft
        self.field_results: list[FieldResult] = []
        self.problems: list[TurnProblem] = []

    def run_tools(self, response: ModelResponse) -> list[ChatMessage]:
        messages = [ChatMessage(role=Role.ASSISTANT, tool_calls=response.tool_calls)]
        for call in response.tool_calls:
            tool = run_tool(call, self.draft)
            self.draft = tool.draft
            self.field_results.extend(tool.field_results)
            if tool.error is not None:
                self.problem(ProblemKind.MALFORMED_TOOL_CALL, tool.error)
            messages.append(ChatMessage(role=Role.TOOL, content=tool.content, tool_name=call.name))
        return messages

    def problem(self, kind: ProblemKind, message: str) -> None:
        self.problems.append(TurnProblem(kind=kind, message=message))

    def fallback(self, kind: ProblemKind, message: str) -> TurnOutcome:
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
    ask = f"Sorry, I didn't quite get that. Could you tell me your {_spoken(still_missing[0])}?"
    return f"{ask} {hint}" if hint else ask


def _spoken(field: str) -> str:
    return field.replace("_", " ")
