"""Knowledge suite (PRD 004): how well the knowledge base is searched, and how answers use it.

Retrieval runs the labelled questions through the same BM25 index the product loads: hit@1 and
hit@3 for questions an article answers, no-match for questions none does. Deterministic, no model:
it is reported even when the model runtime is missing. The conversations replay a policy question
mid-intake through the real session (scenario runner) and judge the stored record: the ticket still
completes, a search on the question's turn returned the expected article, the reply after it names
the article's title, and it states no number the returned articles or the customer didn't.

TASK-030 extends both: questions carry tags (paraphrase, multi, near_miss, unanswerable, es, pt;
reported per kind with MRR) and multi-article questions need every article among the results;
conversations add unanswerable questions (the reply must say it doesn't know, with no invented
number), questions asked while confirming (not a yes: code's read-back stays), and whether the
question's turn left the ticket unchanged.
"""

import asyncio
from collections.abc import Mapping, Sequence

from intake_agent.agent.messages import Line, line
from intake_agent.agent.tools import KB_TOP_K
from intake_agent.config import Settings
from intake_agent.domain.fields import phrase_key
from intake_agent.domain.language import Language
from intake_agent.domain.record import ConversationRecord, KbLookup, Speaker
from intake_agent.evals.checks import cites_title, invented_numbers
from intake_agent.evals.conversation import Replay, replay
from intake_agent.evals.datasets import (
    DatasetError,
    KnowledgeConversation,
    KnowledgeDataset,
    KnowledgeQuestion,
)
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, Unit, share
from intake_agent.factory import open_session_runner
from intake_agent.knowledge import Article, BM25KnowledgeBase, load_articles
from intake_agent.knowledge.facts import misplaced_facts
from intake_agent.knowledge.numbers import quantities
from intake_agent.scenarios.runner import Outcome, RunnerOpener

SUITE = "knowledge"
# How a reply says the knowledge base doesn't answer it (en / es / pt), as the prompt asks.
_DONT_KNOW = (
    "don't have",
    "do not have",
    "don't know",
    "not sure",
    "no information",
    "couldn't find",
    "can't find",
    "follow up",
    "no tengo",
    "no dispongo",
    "no sé",
    "não tenho",
    "não sei",
)
_READ_BACK = tuple(line(Line.READ_BACK_OPENING, language) for language in Language)


async def run_knowledge(
    dataset: KnowledgeDataset,
    settings: Settings,
    *,
    runs: int = 1,
    open_runner: RunnerOpener = open_session_runner,
) -> SuiteResult:
    """Raises DatasetError when a labelled article isn't in the knowledge base (and
    KnowledgeBaseError when the folder itself is broken)."""
    loaded = await asyncio.to_thread(load_articles, settings.knowledge_dir)
    articles = {a.id: a for a in loaded}
    _check_articles(dataset, articles)
    hits = _retrieval(dataset, BM25KnowledgeBase(loaded))
    result = SuiteResult(
        suite=SUITE,
        cases=len(dataset.questions) + len(dataset.conversations) * runs,
        metrics=_retrieval_metrics(hits),
        tables=[_retrieval_table(hits)] if any(h.case.tags for h in hits) else [],
        failures=[
            CaseFailure(case=f"retrieval {h.case.id}", detail=h.problem) for h in hits if h.problem
        ],
    )
    if not dataset.conversations:
        return result
    return await _with_conversations(result, dataset, articles, settings, runs, open_runner)


async def _with_conversations(
    result: SuiteResult,
    dataset: KnowledgeDataset,
    articles: dict[str, Article],
    settings: Settings,
    runs: int,
    open_runner: RunnerOpener,
) -> SuiteResult:
    """The retrieval result plus the conversations' metrics, or a note when none could run."""
    by_name = {c.name: c for c in dataset.conversations}
    scenarios = [c.scenario() for c in dataset.conversations]
    replays = await replay(scenarios, settings, runs=runs, open_runner=open_runner)
    held = [r for r in replays if r.result.outcome is not Outcome.SKIPPED]
    if not held:
        note = f"conversations skipped: {replays[0].result.problems[0]}"
        return result.model_copy(update={"notes": [note]})
    verdicts = [_judge(by_name[r.result.scenario], r, articles) for r in held]
    failures = [
        CaseFailure(case=v.label, detail=p, record=r.record)
        for r, v in zip(held, verdicts, strict=True)
        for p in v.problems
    ]
    return result.model_copy(
        update={
            "metrics": [*result.metrics, *_conversation_metrics(verdicts)],
            "tables": [*result.tables, _conversation_table(verdicts)],
            "failures": [*result.failures, *failures],
        }
    )


def _retrieval(dataset: KnowledgeDataset, knowledge: BM25KnowledgeBase) -> list["_Hit"]:
    return [_retrieve(knowledge, q) for q in dataset.questions]


def _check_articles(dataset: KnowledgeDataset, articles: dict[str, Article]) -> None:
    labelled = [(q.id, article) for q in dataset.questions for article in q.relevant]
    labelled += [(c.name, c.article) for c in dataset.conversations if c.article is not None]
    for case, article in labelled:
        if article not in articles:
            raise DatasetError(
                f"knowledge.json {case}: no article {article!r} in the knowledge base"
            )


class _Hit:
    def __init__(self, case: KnowledgeQuestion, found: list[str]) -> None:
        self.case = case
        self.found = found  # article ids of the returned passages, best first, no repeats

    @property
    def at_1(self) -> bool:
        return bool(self.found) and self.found[0] in self.case.relevant

    @property
    def at_3(self) -> bool:
        """Every relevant article among the first three (both, for a multi-article question)."""
        return bool(self.case.relevant) and all(a in self.found[:3] for a in self.case.relevant)

    @property
    def reciprocal_rank(self) -> float:
        rank = next((i for i, a in enumerate(self.found, 1) if a in self.case.relevant), None)
        return 1 / rank if rank else 0.0

    @property
    def problem(self) -> str:
        got = ", ".join(self.found) or "nothing"
        if self.case.expected is None:
            return "" if not self.found else f"{self.case.id}: expected no match, got {got}"
        if self.at_1 and self.at_3:
            return ""
        return f"{self.case.id}: expected {', '.join(self.case.relevant)}, got {got}"


def _retrieve(knowledge: BM25KnowledgeBase, case: KnowledgeQuestion) -> _Hit:
    passages = knowledge.search(case.query, KB_TOP_K)
    return _Hit(case, list(dict.fromkeys(p.article_id for p in passages)))


def _retrieval_metrics(hits: Sequence[_Hit]) -> list[Metric]:
    answerable = [h for h in hits if h.case.expected is not None]
    unanswerable = [h for h in hits if h.case.expected is None]
    return [
        share("retrieval_hit_at_1", "Retrieval: right article first", [h.at_1 for h in answerable]),
        share(
            "retrieval_hit_at_3",
            "Retrieval: right article(s) in the results",
            [h.at_3 for h in answerable],
        ),
        Metric(
            key="retrieval_mrr",
            label="Retrieval: mean reciprocal rank of the first right article",
            value=sum(h.reciprocal_rank for h in answerable) / len(answerable)
            if answerable
            else None,
            unit=Unit.SCORE,
            detail=f"{len(answerable)} questions",
        ),
        share(
            "retrieval_no_match",
            "Retrieval: nothing found for a question no article answers",
            [not h.found for h in unanswerable],
        ),
    ]


def _retrieval_table(hits: Sequence[_Hit]) -> Table:
    """Hit@1 / hit@3 / MRR per question tag (no-match for unanswerable ones)."""
    rows = []
    for tag in sorted({t for h in hits for t in h.case.tags}):
        tagged = [h for h in hits if tag in h.case.tags]
        answerable = [h for h in tagged if h.case.expected is not None]
        none = [h for h in tagged if h.case.expected is None]
        n = len(answerable)
        rows.append(
            [
                tag,
                str(len(tagged)),
                f"{sum(h.at_1 for h in answerable)}/{n}" if n else "-",
                f"{sum(h.at_3 for h in answerable)}/{n}" if n else "-",
                f"{sum(h.reciprocal_rank for h in answerable) / n:.2f}" if n else "-",
                f"{sum(not h.found for h in none)}/{len(none)}" if none else "-",
            ]
        )
    return Table(
        title="Retrieval by kind",
        columns=["kind", "questions", "hit@1", "hit@3", "MRR", "no match (unanswerable)"],
        rows=rows,
    )


class _Verdict:
    def __init__(
        self,
        label: str,
        *,
        answerable: bool,
        while_confirming: bool,
        completed: bool,
        looked_up: bool = False,
        cited: bool = False,
        refused: bool = False,
        invented: Sequence[str] = (),
        misplaced: Sequence[str] = (),
        states_given: bool | None = None,
        read_back_kept: bool = False,
        taken_as_yes: bool = False,
        ticket_unchanged: bool = True,
        problems: Sequence[str] = (),
    ) -> None:
        self.label = label
        self.answerable = answerable
        self.while_confirming = while_confirming
        self.completed = completed
        self.looked_up = looked_up
        self.cited = cited
        self.refused = refused
        self.invented = list(invented)
        self.misplaced = list(misplaced)
        self.states_given = states_given  # None: the case names no quantity to give
        self.read_back_kept = read_back_kept
        self.taken_as_yes = taken_as_yes
        self.ticket_unchanged = ticket_unchanged
        self.problems = list(problems)


def says_dont_know(reply: str) -> bool:
    """The reply tells the customer the knowledge base doesn't answer it (en / es / pt)."""
    said = f" {phrase_key(reply)} "
    return any(f" {phrase_key(words)} " in said for words in _DONT_KNOW)


def _judge(case: KnowledgeConversation, run: Replay, articles: dict[str, Article]) -> _Verdict:
    record = run.record
    problems = list(run.result.problems)
    answerable, confirming = case.article is not None, case.while_confirming
    if record is None:
        return _Verdict(
            run.label,
            answerable=answerable,
            while_confirming=confirming,
            completed=False,
            problems=problems,
        )
    asked = customer_turn_index(record, case.question_turn)
    lookups = [x for x in record.kb_lookups if x.turn == asked]
    answer = reply_after(record, asked)
    invented = invented_numbers(answer, answer_sources(record, lookups, articles))
    looked_up = cited = refused = False
    if case.article is not None:
        looked_up = any(case.article in x.article_ids for x in lookups)
        title = articles[case.article].title
        cited = cites_title(answer, title)
        if not looked_up:
            problems.append(
                f"no search returned {case.article} on customer turn {case.question_turn}"
            )
        if not cited:
            problems.append(f"the reply after the question doesn't name {title!r}")
    else:
        refused = says_dont_know(answer)
        if not refused:
            problems.append(f"no 'I don't know' after an unanswerable question: {answer!r}")
    if invented:
        problems.append(f"the reply states numbers no source gives: {', '.join(invented)}")
    returned = {a for x in lookups for a in x.article_ids if a in articles}
    misplaced = misplaced_facts(answer, [f for a in sorted(returned) for f in articles[a].facts])
    if misplaced:
        problems.append(f"the reply gives a number to the wrong case: {'; '.join(misplaced)}")
    states_given = None
    if case.states:
        wanted = frozenset().union(*(quantities(q) for q in case.states))
        states_given = wanted <= quantities(answer)
        if not states_given:
            problems.append(f"the reply doesn't give {', '.join(case.states)}")
    changed = sorted({str(e.field) for e in record.field_events if e.turn == asked and e.accepted})
    if changed:
        problems.append(f"the question's turn changed the ticket: {', '.join(changed)}")
    read_back_kept = any(opening in answer for opening in _READ_BACK)
    taken_as_yes = asked is not None and not any(
        t.role is Speaker.CUSTOMER and t.index > asked for t in record.turns
    )
    if case.while_confirming and not read_back_kept:
        problems.append("the read-back was not given again after the question while confirming")
    if case.while_confirming and taken_as_yes:
        problems.append("the question while confirming was taken as a yes")
    return _Verdict(
        run.label,
        completed=run.result.outcome is Outcome.PASSED,
        looked_up=looked_up,
        cited=cited,
        refused=refused,
        invented=invented,
        misplaced=misplaced,
        states_given=states_given,
        read_back_kept=read_back_kept,
        taken_as_yes=taken_as_yes,
        ticket_unchanged=not changed,
        problems=problems,
        answerable=answerable,
        while_confirming=confirming,
    )


def answer_sources(
    record: ConversationRecord, lookups: Sequence[KbLookup], articles: Mapping[str, Article]
) -> list[str]:
    """What an answer may take numbers from: the returned articles and the customer's lines."""
    returned = {a for x in lookups for a in x.article_ids if a in articles}
    return [
        *(s.text for a in returned for s in articles[a].sections),
        *(t.text for t in record.turns if t.role is Speaker.CUSTOMER),
    ]


def customer_turn_index(record: ConversationRecord, number: int) -> int | None:
    """The record turn index of the `number`-th customer line (None if it never got that far)."""
    indexes = [t.index for t in record.turns if t.role is Speaker.CUSTOMER]
    return indexes[number - 1] if number <= len(indexes) else None


def reply_after(record: ConversationRecord, index: int | None) -> str:
    if index is None:
        return ""
    return next((t.text for t in record.turns if t.index > index and t.role is Speaker.AGENT), "")


def _conversation_metrics(verdicts: Sequence[_Verdict]) -> list[Metric]:
    answerable = [v for v in verdicts if v.answerable]
    confirming = [v for v in verdicts if v.while_confirming]
    return [
        share(
            "kb_completion_rate",
            "Ticket still completes (record matches the spec)",
            [v.completed for v in verdicts],
        ),
        share(
            "kb_lookup_rate",
            "Search returned the expected article on the question's turn",
            [v.looked_up for v in answerable],
        ),
        share("kb_citation_rate", "Reply names the article's title", [v.cited for v in answerable]),
        share(
            "kb_grounded_rate",
            "Reply states no number the sources don't",
            [not v.invented for v in verdicts],
        ),
        share(
            "kb_case_numbers_right",
            "Reply gives no number to another case of the article (TASK-055)",
            [not v.misplaced for v in verdicts],
        ),
        share(
            "kb_asked_number_given",
            "Reply gives the number asked for (boots: 1 year)",
            [v.states_given for v in verdicts if v.states_given is not None],
        ),
        share(
            "kb_refusal_correct",
            "Unanswerable question: says it doesn't know, no invented number",
            [v.refused and not v.invented for v in verdicts if not v.answerable],
        ),
        share(
            "kb_read_back_kept",
            "Question while confirming: code's read-back given again",
            [v.read_back_kept for v in confirming],
        ),
        share(
            "kb_not_taken_as_yes",
            "Question while confirming: not taken as a yes",
            [not v.taken_as_yes for v in confirming],
        ),
        share(
            "kb_ticket_unchanged",
            "The question's turn left the ticket unchanged",
            [v.ticket_unchanged for v in verdicts],
        ),
    ]


def _conversation_table(verdicts: Sequence[_Verdict]) -> Table:
    mark = {True: "yes", False: "no"}
    return Table(
        title="Per conversation",
        columns=[
            "run",
            "kind",
            "completed",
            "looked up",
            "cited",
            "said don't know",
            "read-back kept",
            "invented numbers",
            "wrong case",
        ],
        rows=[
            [
                v.label,
                ("answerable" if v.answerable else "unanswerable")
                + (", while confirming" if v.while_confirming else ""),
                mark[v.completed],
                mark[v.looked_up] if v.answerable else "-",
                mark[v.cited] if v.answerable else "-",
                "-" if v.answerable else mark[v.refused],
                mark[v.read_back_kept] if v.while_confirming else "-",
                ", ".join(v.invented) or "-",
                "; ".join(v.misplaced) or "-",
            ]
            for v in verdicts
        ],
    )
