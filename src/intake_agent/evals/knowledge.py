"""Knowledge suite (PRD 004): how well the knowledge base is searched, and how answers use it.

Retrieval runs the labelled questions through the same BM25 index the product loads: hit@1 and
hit@3 for questions an article answers, no-match for questions none does. Deterministic, no model:
it is reported even when the model runtime is missing. The conversations replay a policy question
mid-intake through the real session (scenario runner) and judge the stored record: the ticket still
completes, a search on the question's turn returned the expected article, the reply after it names
the article's title, and it states no number the returned articles or the customer didn't.
"""

import asyncio
from collections.abc import Mapping, Sequence

from intake_agent.agent.tools import KB_TOP_K
from intake_agent.config import Settings
from intake_agent.domain.record import ConversationRecord, KbLookup, Speaker
from intake_agent.evals.checks import cites_title, invented_numbers
from intake_agent.evals.conversation import Replay, replay
from intake_agent.evals.datasets import (
    DatasetError,
    KnowledgeConversation,
    KnowledgeDataset,
    KnowledgeQuestion,
)
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, share
from intake_agent.factory import open_session_runner
from intake_agent.knowledge import Article, BM25KnowledgeBase, load_articles
from intake_agent.scenarios.runner import Outcome, RunnerOpener

SUITE = "knowledge"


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
    failures = [CaseFailure(case=v.label, detail=p) for v in verdicts for p in v.problems]
    return result.model_copy(
        update={
            "metrics": [*result.metrics, *_conversation_metrics(verdicts)],
            "tables": [_conversation_table(verdicts)],
            "failures": [*result.failures, *failures],
        }
    )


def _retrieval(dataset: KnowledgeDataset, knowledge: BM25KnowledgeBase) -> list["_Hit"]:
    return [_retrieve(knowledge, q) for q in dataset.questions]


def _check_articles(dataset: KnowledgeDataset, articles: dict[str, Article]) -> None:
    labelled = [(q.id, q.expected) for q in dataset.questions if q.expected is not None]
    labelled += [(c.name, c.article) for c in dataset.conversations]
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
        return self.found[:1] == [self.case.expected]

    @property
    def at_3(self) -> bool:
        return self.case.expected in self.found[:3]

    @property
    def problem(self) -> str:
        got = ", ".join(self.found) or "nothing"
        if self.case.expected is None:
            return "" if not self.found else f"{self.case.id}: expected no match, got {got}"
        if self.at_1:
            return ""
        return f"{self.case.id}: expected {self.case.expected}, got {got}"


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
            "Retrieval: right article in the results",
            [h.at_3 for h in answerable],
        ),
        share(
            "retrieval_no_match",
            "Retrieval: nothing found for a question no article answers",
            [not h.found for h in unanswerable],
        ),
    ]


class _Verdict:
    def __init__(
        self,
        label: str,
        completed: bool,
        looked_up: bool,
        cited: bool,
        invented: list[str],
        problems: list[str],
    ) -> None:
        self.label = label
        self.completed = completed
        self.looked_up = looked_up
        self.cited = cited
        self.invented = invented
        self.problems = problems


def _judge(case: KnowledgeConversation, run: Replay, articles: dict[str, Article]) -> _Verdict:
    record = run.record
    problems = list(run.result.problems)
    if record is None:
        return _Verdict(run.label, False, False, False, [], problems)
    asked = customer_turn_index(record, case.question_turn)
    lookups = [x for x in record.kb_lookups if x.turn == asked]
    looked_up = any(case.article in x.article_ids for x in lookups)
    answer = reply_after(record, asked)
    title = articles[case.article].title
    cited = cites_title(answer, title)
    invented = invented_numbers(answer, answer_sources(record, lookups, articles))
    if not looked_up:
        problems.append(f"no search returned {case.article} on customer turn {case.question_turn}")
    if not cited:
        problems.append(f"the reply after the question doesn't name {title!r}")
    if invented:
        problems.append(f"the reply states numbers no source gives: {', '.join(invented)}")
    completed = run.result.outcome is Outcome.PASSED
    return _Verdict(run.label, completed, looked_up, cited, invented, problems)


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
    return [
        share(
            "kb_completion_rate",
            "Ticket still completes (record matches the spec)",
            [v.completed for v in verdicts],
        ),
        share(
            "kb_lookup_rate",
            "Search returned the expected article on the question's turn",
            [v.looked_up for v in verdicts],
        ),
        share("kb_citation_rate", "Reply names the article's title", [v.cited for v in verdicts]),
        share(
            "kb_grounded_rate",
            "Reply states no number the sources don't",
            [not v.invented for v in verdicts],
        ),
    ]


def _conversation_table(verdicts: Sequence[_Verdict]) -> Table:
    mark = {True: "yes", False: "no"}
    return Table(
        title="Per conversation",
        columns=["run", "completed", "looked up", "cited", "invented numbers"],
        rows=[
            [
                v.label,
                mark[v.completed],
                mark[v.looked_up],
                mark[v.cited],
                ", ".join(v.invented) or "-",
            ]
            for v in verdicts
        ],
    )
