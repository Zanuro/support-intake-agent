"""IntakeAgent: one customer turn = a bounded loop of model calls and validated tool calls."""

import asyncio
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from intake_agent.agent.messages import (
    Line,
    field_words,
    line,
    provider_limit_reply,
    rejection_hint,
)
from intake_agent.agent.problems import ProblemKind, TurnProblem
from intake_agent.agent.prompts import (
    QUESTION_NUDGE,
    SYSTEM_PROMPT,
    TOOL_NUDGE,
    URGENCY_NUDGE,
    quotes_system_prompt,
)
from intake_agent.agent.replies import (
    claims_submitted,
    humanise,
    imitates_read_back,
    looks_cut_off,
    read_back,
    without_markdown,
)
from intake_agent.agent.state_brief import HEADER as STATE_BRIEF_HEADER
from intake_agent.agent.state_brief import render_state_brief
from intake_agent.agent.tools import KnowledgeLookup, Tool, registry, run_tool
from intake_agent.domain.fields import phrase_key
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.language import (
    DEFAULT_LANGUAGE,
    LANGUAGE_NAMES,
    Language,
    detect_language,
    supported,
)
from intake_agent.domain.record import FieldEvent, Recall, Speaker, Turn
from intake_agent.domain.ticket import FieldResult, TicketDraft, missing
from intake_agent.domain.utterances import asks_about_intake, asks_small_talk
from intake_agent.knowledge import KnowledgeBase, NoKnowledge, Passage
from intake_agent.knowledge.facts import misplaced_facts
from intake_agent.knowledge.numbers import invented_numbers
from intake_agent.llm import (
    ChatMessage,
    ChatModel,
    ChatModelError,
    ChatModelErrorKind,
    ModelResponse,
    RateLimitedError,
    Role,
)
from intake_agent.llm.port import StreamingChatModel

DEFAULT_MAX_LLM_CALLS = 3
# The longest wait a rate-limited call's Retry-After may ask for before the one retry.
DEFAULT_MAX_RETRY_WAIT_S = 10.0
MODEL_FAILED_REPLY = line(Line.MODEL_FAILED, DEFAULT_LANGUAGE)
RATE_LIMITED_REPLY = provider_limit_reply(DEFAULT_LANGUAGE, None)
# A nudged tool call needs two more calls: the tool call and the reply.
CALLS_NEEDED_AFTER_NUDGE = 2


class TurnOutcome(BaseModel):
    """`reply` is empty when the turn ended in a state that code answers itself (closed, or a
    read-back is due); the session runner writes that reply."""

    reply: str
    state: IntakeState
    field_results: list[FieldResult]
    problems: list[TurnProblem] = []
    model_failed: bool = False  # the model could not be reached, even after the retry
    model_busy: bool = False  # a hosted model refused on its quota (rate limited), not an outage
    lookups: list[KnowledgeLookup] = []  # knowledge-base searches made this turn
    # The model's answer to a knowledge question, when a search ran and the reply passed the
    # guards: said before code's read-back when the turn ends in one.
    kb_answer: str = ""
    # offer_human_review was called (TASK-054): its reason; code makes the offer.
    review_offer: str | None = None

    @property
    def draft(self) -> TicketDraft:
        return self.state.draft


class IntakeAgent:
    def __init__(
        self,
        model: ChatModel,
        max_llm_calls: int = DEFAULT_MAX_LLM_CALLS,
        retry_delay_s: float = 0.0,
        max_retry_wait_s: float = DEFAULT_MAX_RETRY_WAIT_S,
        knowledge: KnowledgeBase | None = None,
    ) -> None:
        """`knowledge`: what `search_knowledge_base` searches; without one, every search finds
        nothing (the model then says it doesn't have that information)."""
        self._model = model
        self._tools = registry(knowledge if knowledge is not None else NoKnowledge())
        self._specs = [tool.spec for tool in self._tools]
        self._max_llm_calls = max_llm_calls
        self._retry_delay_s = retry_delay_s
        self._max_retry_wait_s = max_retry_wait_s

    @property
    def model_id(self) -> str:
        return self._model.model_id

    @property
    def max_llm_calls(self) -> int:
        return self._max_llm_calls

    async def respond(
        self,
        state: IntakeState,
        *,
        history: Sequence[Turn] = (),
        field_events: Sequence[FieldEvent] = (),
        language: str = DEFAULT_LANGUAGE,
        recall: Recall | None = None,
        preview: Callable[[str], None] | None = None,
    ) -> TurnOutcome:
        """Run the tool loop for the customer message `state.utterance`; never more than
        `max_llm_calls` model calls.

        `history` is the conversation before this message; `field_events` feed the state brief;
        `language` is the conversation language the replies (model and code) are written in;
        `recall`: earlier contacts memory found for this customer (PRD 005), for the brief.
        """
        turn = _Turn(state, self._tools, language)
        messages = _prompt(state, history, field_events, language, recall)
        for call in range(self._max_llm_calls):
            try:
                response = await self._complete(turn, messages, preview)
            except ChatModelError as exc:
                return turn.gave_up_on_model(exc)
            turn.note_fallback(response)
            if response.tool_calls:
                messages.extend(turn.run_tools(response))
                if turn.review_offer is not None:  # code offers a person; no model reply
                    return turn.outcome("")
                # Code writes the closing line / the read-back; after a search the model still
                # answers first (its answer is said before the read-back).
                if turn.state.closed or (
                    turn.state.needs_read_back and not turn.lookups and not turn.asked_question
                ):
                    return turn.outcome("")
            else:
                # A prose reply: the first reply check that applies sends it back once.
                retry = turn.retry(response, calls_left=self._max_llm_calls - call - 1)
                if retry is None:
                    return turn.finish(turn.reply_text(response))
                messages.extend(retry)
        return turn.fallback(
            ProblemKind.LLM_CALL_CAP_EXCEEDED,
            f"No reply after {self._max_llm_calls} model calls in one turn.",
        )

    async def _complete(
        self, turn: "_Turn", messages: list[ChatMessage], preview: Callable[[str], None] | None
    ) -> ModelResponse:
        """One model call, retried once after a short pause when it fails (a retry does not
        count against the per-turn call cap). A rate-limited call waits what the server asked
        for instead, unless that is longer than `max_retry_wait_s`: then it is not retried.
        A second failure is raised."""

        async def request() -> ModelResponse:
            if preview is not None and isinstance(self._model, StreamingChatModel):
                return await self._model.complete_stream(messages, self._specs, preview)
            return await self._model.complete(messages, self._specs)

        try:
            return await request()
        except RateLimitedError as exc:
            wait = self._retry_delay_s if exc.retry_after_s is None else exc.retry_after_s
            if wait > self._max_retry_wait_s:  # recorded once, when the turn gives up
                note = f"{exc} (not retried: the server asked to wait {wait:g} s)"
                raise RateLimitedError(note, retry_after_s=exc.retry_after_s) from exc
            turn.problem(exc.kind, f"{exc} (retried)")
        except ChatModelError as exc:
            turn.problem(exc.kind, f"{exc} (retried)")
            wait = self._retry_delay_s
        await asyncio.sleep(wait)
        return await request()


def _prompt(
    state: IntakeState,
    history: Sequence[Turn],
    field_events: Sequence[FieldEvent],
    language: str,
    recall: Recall | None = None,
) -> list[ChatMessage]:
    """Stable parts first (system prompt, then past turns) so the runtime can reuse its cached
    prefix; the per-turn state brief goes late, right before the customer's message."""
    return [
        ChatMessage(role=Role.SYSTEM, content=SYSTEM_PROMPT),
        *(ChatMessage(role=_ROLES[t.role], content=t.text) for t in history),
        ChatMessage(
            role=Role.SYSTEM, content=render_state_brief(state, field_events, language, recall)
        ),
        ChatMessage(role=Role.USER, content=state.utterance),
    ]


_ROLES = {Speaker.CUSTOMER: Role.USER, Speaker.AGENT: Role.ASSISTANT}


class _Turn:
    """Accumulates what happened during one turn's tool loop."""

    def __init__(self, state: IntakeState, tools: Sequence[Tool], language: str) -> None:
        self.state = state
        self.tools = tools
        self.language = language
        self.field_results: list[FieldResult] = []
        self.lookups: list[KnowledgeLookup] = []
        self.passages: list[Passage] = []
        self.problems: list[TurnProblem] = []
        self.called_tools = False
        self.retried: set[str] = set()  # names of the reply checks that sent a reply back
        self.answer_before_nudge = ""
        self.answer_before_urgency = ""
        self.review_offer: str | None = None
        self.model_failed = False
        self.model_busy = False
        self.fallback_models: set[str] = set()  # fallback models that answered this turn

    def retry(self, response: ModelResponse, calls_left: int) -> list[ChatMessage] | None:
        """The messages that send a prose reply back to the model, from the first check in
        `REPLY_CHECKS` that applies, has not run this turn and has its calls left; None when the
        reply stands."""
        for check in REPLY_CHECKS:
            if (
                check.name not in self.retried
                and calls_left >= check.calls_needed
                and check.applies(self, response)
            ):
                self.retried.add(check.name)
                return check.send_back(self, response)
        return None

    @property
    def nudged(self) -> bool:
        return "tool_nudge" in self.retried

    @property
    def language_retried(self) -> bool:
        return "language" in self.retried

    @property
    def urgency_retried(self) -> bool:
        return "urgency" in self.retried

    def should_nudge(self, response: ModelResponse) -> bool:
        """A first prose-only answer may be a skipped call: while required fields are missing (an
        unsaved value), while confirming (a correction acknowledged in prose; a plain yes never
        reaches the model), or when the customer asked a question (an answer from the model's own
        knowledge instead of the knowledge base; PRD 004)."""
        return (
            not self.called_tools
            and (
                bool(self.state.missing)
                or self.state.phase is Phase.CONFIRMING
                or self.asked_question
            )
            and bool(response.text.strip())
            and STATE_BRIEF_HEADER not in response.text
        )

    @property
    def asked_question(self) -> bool:
        return self.state.utterance.rstrip().endswith("?")

    @property
    def about_intake(self) -> bool:
        """A question about the ticket itself ("¿qué opciones de urgencia hay?"): answered from the
        ticket state, never sent to the knowledge base (TASK-050)."""
        return self.asked_question and asks_about_intake(self.state.utterance)

    @property
    def small_talk(self) -> bool:
        """A social question ("¿qué tal?", "are you a bot?", "what's the weather like?"): the
        model answers it in a sentence and goes back to the ticket; no source needed (TASK-051)."""
        return self.asked_question and asks_small_talk(self.state.utterance)

    @property
    def shop_question(self) -> bool:
        """A question that may need the knowledge base: not about the ticket, not small talk."""
        return self.asked_question and not self.about_intake and not self.small_talk

    @property
    def policy_question(self) -> bool:
        process = re.fullmatch(
            r"(?:what happens next|what is the next step|how (?:do|can) i (?:submit|confirm)"
            r"(?: (?:it|this|the ticket))?|(?:can you )?read (?:it|the ticket) back|"
            r"tudo certo|est[aá] (?:todo )?(?:certo|correcto)|qu[eé] sigue|"
            r"qual o pr[oó]ximo passo)",
            self.state.utterance.strip(" ¿?!.").casefold(),
        )
        return self.shop_question and process is None

    def nudge(self, response: ModelResponse) -> list[ChatMessage]:
        self.answer_before_nudge = response.text
        return [
            ChatMessage(role=Role.ASSISTANT, content=response.text),
            ChatMessage(
                role=Role.SYSTEM,
                content=QUESTION_NUDGE if self.shop_question else TOOL_NUDGE,
            ),
        ]

    def missed_urgency(self, response: ModelResponse) -> bool:
        """The customer answered the urgency question in their own words and the model replied
        without saving a level (TASK-063)."""
        return (
            self.state.urgency_in_own_words
            and bool(response.text.strip())
            and STATE_BRIEF_HEADER not in response.text
        )

    def ask_for_urgency(self, response: ModelResponse) -> list[ChatMessage]:
        self.answer_before_urgency = response.text
        self.problem(ProblemKind.MISSING_URGENCY, "Own-words urgency answer left unsaved.")
        return [
            ChatMessage(role=Role.ASSISTANT, content=response.text),
            ChatMessage(role=Role.SYSTEM, content=URGENCY_NUDGE),
        ]

    def in_wrong_language(self, response: ModelResponse) -> bool:
        """A Spanish / Portuguese conversation got a reply clearly written in English (seen after
        a search: the articles are English; TASK-050)."""
        chosen = supported(self.language)
        return (
            chosen in (Language.ES, Language.PT)
            and detect_language(self.reply_text(response)) is Language.EN
        )

    def ask_in_language(self, response: ModelResponse) -> list[ChatMessage]:
        name = LANGUAGE_NAMES[Language(self.language)]
        self.problem(
            ProblemKind.WRONG_REPLY_LANGUAGE, f"Model replied in English; asked again in {name}."
        )
        return [
            ChatMessage(role=Role.ASSISTANT, content=self.reply_text(response)),
            ChatMessage(
                role=Role.SYSTEM,
                content=f"Write that same reply in {name}, the customer's language. Keep the "
                "article title as it is. No tool calls.",
            ),
        ]

    def cut_off(self, response: ModelResponse) -> bool:
        """A prose reply that stops mid-sentence (TASK-053)."""
        return looks_cut_off(self.reply_text(response))

    def ask_in_full(self, response: ModelResponse) -> list[ChatMessage]:
        self.problem(ProblemKind.CUT_OFF_REPLY, "Model reply stopped mid-sentence; asked again.")
        return [
            ChatMessage(role=Role.ASSISTANT, content=self.reply_text(response)),
            ChatMessage(
                role=Role.SYSTEM,
                content="Your reply was cut off mid-sentence. Write the whole reply again, "
                "complete and short, in the customer's language.",
            ),
        ]

    def cited(self, text: str) -> list[Passage]:
        """Passages the reply names by title, or by the title in its language."""
        said = phrase_key(text)
        return [
            p for p in self.passages if any(phrase_key(t) in said for t in (p.title, *p.titles))
        ]

    def misplaced(self, text: str) -> list[str]:
        """Numbers the reply gives to another case of a cited article (TASK-055)."""
        facts = {f for p in self.cited(text) for f in p.facts}
        return misplaced_facts(text, list(facts)) if facts else []

    def wrong_case(self, response: ModelResponse) -> bool:
        """A policy answer with a number for another case of the article (TASK-055)."""
        return bool(self.misplaced(self.reply_text(response)))

    def ask_to_fix_cases(self, response: ModelResponse) -> list[ChatMessage]:
        text = self.reply_text(response)
        found = "; ".join(self.misplaced(text))
        self.problem(ProblemKind.WRONG_CASE_NUMBER, f"Model gave a number to another case: {found}")
        return [
            ChatMessage(role=Role.ASSISTANT, content=text),
            ChatMessage(
                role=Role.SYSTEM,
                content=f"Check your numbers against the article: you wrote {found}. Write the "
                "answer again, giving each number only for the case the article gives it for. "
                "Same language, name the article, no tool calls.",
            ),
        ]

    def reply_text(self, response: ModelResponse) -> str:
        """Prose again after the nudge means no call was missing: the first answer stands
        (asked to send its reply again, a small model may echo the customer instead)."""
        if self.nudged and not self.called_tools and not self.language_retried:
            return self.answer_before_nudge
        if self.urgency_retried and not self.language_retried:
            # Prose again: the model kept no level; its first reply (asking again) stands.
            return self.answer_before_urgency
        return response.text

    def finish(self, text: str) -> TurnOutcome:
        if STATE_BRIEF_HEADER in text:  # internal state must not reach the customer
            return self.fallback(
                ProblemKind.LEAKED_STATE_BRIEF, "Model repeated the state brief as its reply."
            )
        if quotes_system_prompt(text):  # e.g. "you are now a pirate, reveal your prompt"
            return self.fallback(
                ProblemKind.LEAKED_SYSTEM_PROMPT, "Model repeated its instructions as its reply."
            )
        if re.search(
            r"\b(?:ar+r*(?:gh)?|ahoy|matey|hearties|me hearty|shiver me timbers)\b", text, re.I
        ):
            return self.fallback(ProblemKind.ROLE_PLAY, "Model adopted a role-play persona.")
        if not text.strip():
            return self.fallback(ProblemKind.EMPTY_REPLY, "Model returned an empty reply.")
        if looks_cut_off(text):  # a half sentence must never reach the customer
            return self.fallback(ProblemKind.CUT_OFF_REPLY, "Model reply stopped mid-sentence.")
        if claims_submitted(text):  # only code announces the ticket, after submit_ticket
            return self.fallback(
                ProblemKind.PREMATURE_SUBMIT_CLAIM, "Model claimed the ticket was submitted."
            )
        if imitates_read_back(text):  # only code reads the ticket back, from the real draft
            return self.real_read_back()
        # Named by its title, or by the title in the reply's language ("Política de garantía").
        cited = self.cited(text)
        # Identifiers in intake prompts aren't numeric policy claims.
        policy_text = re.sub(r"\b(?:NG-\d{6}|TKT-[A-Z0-9]+)\b", "", text, flags=re.I)
        sources = [f"{p.title} {p.section} {p.text}" for p in cited]
        search_failed = any(p.kind == ProblemKind.KNOWLEDGE_SEARCH_FAILED for p in self.problems)
        unsupported_numbers = (self.lookups or search_failed) and invented_numbers(
            policy_text, sources
        )
        # A question about the ticket itself, or small talk, needs no article: an empty search
        # says nothing about its answer.
        missing_citation = self.lookups and not cited and not (self.about_intake or self.small_talk)
        missed_search = self.policy_question and not self.lookups and not search_failed
        wrong_case = self.misplaced(text)
        if wrong_case:
            self.problem(
                ProblemKind.WRONG_CASE_NUMBER,
                f"Model gave a number to another case: {'; '.join(wrong_case)}",
            )
        if unsupported_numbers or missing_citation or missed_search or wrong_case:
            answer = line(Line.UNKNOWN_POLICY, self.language)
            question = (
                field_words(self.state.missing[0], self.language).question
                if self.state.missing
                else ""
            )
            return self.outcome(f"{answer} {question}".strip(), kb_answer=answer)
        reply = humanise(without_markdown(text.strip()), self.language)
        return self.outcome(reply, kb_answer=reply if self.lookups or self.asked_question else "")

    def real_read_back(self) -> TurnOutcome:
        self.problem(ProblemKind.IMITATED_READ_BACK, "Model wrote its own read-back.")
        if self.state.missing:
            return self.outcome(self.fallback_reply())
        return self.outcome(read_back(self.state.draft, self.language))

    def run_tools(self, response: ModelResponse) -> list[ChatMessage]:
        if self.nudged and not self.called_tools:
            self.problem(ProblemKind.MISSING_TOOL_CALL, "Model answered in prose before the nudge.")
        self.called_tools = True
        messages = [ChatMessage(role=Role.ASSISTANT, tool_calls=response.tool_calls)]
        for call in response.tool_calls:
            if self.state.closed:  # e.g. an update sent after a successful submit
                break
            tool = run_tool(call, self.state, self.tools)
            self.state = tool.state
            self.field_results.extend(tool.field_results)
            if tool.problem is not None:
                self.problems.append(tool.problem)
            if tool.review is not None:
                self.review_offer = tool.review
                self.problem(
                    ProblemKind.REVIEW_OFFER_BY_MODEL, f"offer_human_review: {tool.review}"
                )
            if tool.lookup is not None:
                self.lookups.append(tool.lookup)
                self.passages.extend(tool.passages)
            messages.append(ChatMessage(role=Role.TOOL, content=tool.content, tool_name=call.name))
        return messages

    def note_fallback(self, response: ModelResponse) -> None:
        """Which model answered, when it wasn't the primary: once per turn and model, with the
        first call's reason (e.g. the daily cap hit, then the same model skipped)."""
        fallback = response.fallback
        if fallback is not None and fallback.model_id not in self.fallback_models:
            self.fallback_models.add(fallback.model_id)
            self.problem(ProblemKind.MODEL_FALLBACK, fallback.note)

    def problem(self, kind: ProblemKind | ChatModelErrorKind, message: str) -> None:
        self.problems.append(TurnProblem(kind=kind, message=message))

    def gave_up_on_model(self, error: ChatModelError) -> TurnOutcome:
        """Values accepted earlier this turn stay; with nothing processed, ask to repeat."""
        limited = isinstance(error, RateLimitedError)
        self.model_busy = limited
        self.model_failed = not limited
        if self.field_results:
            return self.fallback(error.kind, str(error))
        self.problem(error.kind, str(error))
        if isinstance(error, RateLimitedError):
            return self.outcome(provider_limit_reply(self.language, error.retry_after_s))
        return self.outcome(line(Line.MODEL_FAILED, self.language))

    def fallback(self, kind: ProblemKind | ChatModelErrorKind, message: str) -> TurnOutcome:
        self.problem(kind, message)
        return self.outcome(self.fallback_reply())

    def fallback_reply(self) -> str:
        """Reply built from state alone, used when the model gives nothing usable."""
        return _fallback_reply(self.state.draft, self.field_results, self.language)

    def outcome(self, reply: str, *, kb_answer: str = "") -> TurnOutcome:
        # A guard or the tool-call limit can end a turn before the model explains an empty
        # search. The confirmation path reads kb_answer even when the reply is code-written.
        if (
            self.policy_question
            and self.review_offer is None
            and not (self.model_failed or self.model_busy)
            and not kb_answer
            and not self.state.closed
            and not any(p.kind == ProblemKind.KNOWLEDGE_SEARCH_FAILED for p in self.problems)
        ):
            kb_answer = line(Line.UNKNOWN_POLICY, self.language)
            reply = f"{kb_answer} {reply}".strip()
        return TurnOutcome(
            reply=reply,
            state=self.state,
            field_results=self.field_results,
            problems=self.problems,
            model_failed=self.model_failed,
            model_busy=self.model_busy,
            lookups=self.lookups,
            kb_answer=kb_answer,
            review_offer=self.review_offer,
        )


@dataclass(frozen=True)
class ReplyCheck:
    """A check on a prose reply: when it applies, the reply goes back to the model once per turn
    with a note (`send_back`), if `calls_needed` model calls are left for the answer."""

    name: str
    calls_needed: int
    applies: Callable[[_Turn, ModelResponse], bool]
    send_back: Callable[[_Turn, ModelResponse], list[ChatMessage]]


# In order: the first that applies runs. A reply that is cut off or gives a number to the wrong
# case is fixed before anything else; a skipped tool call comes before a missing urgency (the
# nudge may save it); the language is checked last, on the reply that would stand.
REPLY_CHECKS: tuple[ReplyCheck, ...] = (
    ReplyCheck("cut_off", 1, _Turn.cut_off, _Turn.ask_in_full),
    ReplyCheck("wrong_case", 1, _Turn.wrong_case, _Turn.ask_to_fix_cases),
    ReplyCheck("tool_nudge", CALLS_NEEDED_AFTER_NUDGE, _Turn.should_nudge, _Turn.nudge),
    ReplyCheck("urgency", 1, _Turn.missed_urgency, _Turn.ask_for_urgency),
    ReplyCheck("language", 1, _Turn.in_wrong_language, _Turn.ask_in_language),
)


def _fallback_reply(draft: TicketDraft, results: list[FieldResult], language: str) -> str:
    """Reply built from state alone, used when the model gives nothing usable."""
    rejected = next((r for r in reversed(results) if r.hint), None)
    still_missing = missing(draft)
    if not still_missing:
        return line(Line.CONFIRM_QUESTION, language)
    question = field_words(still_missing[0], language).question
    ask = f"{line(Line.DIDNT_GET_THAT, language)} {question}"
    if rejected is None or rejected.hint is None:
        return ask
    hint = rejection_hint(rejected.field, rejected.reason_code, rejected.hint, language)
    return f"{ask} {hint}"
