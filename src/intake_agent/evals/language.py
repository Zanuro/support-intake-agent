"""Language suite (TASK-030): how the agent does in English, Spanish and Portuguese, each part
reported per language with its N.

a. detection: labelled customer turns through the product's detector (pure code, no model);
b. extraction: the extraction dataset's first turns through the real agent, scored per language;
c. reply language: the es / pt scenarios through the real session (factory-built), judged on the
   stored record: spec passed, agent turns in the customer's language, read-back and closing line;
d. knowledge: es / pt conversations with a policy question mid-intake (search, article, answer
   language, title named, no invented numbers);
e. summary: es / pt records summarised again; the summary must be English and state the facts;
f. speech: lines spoken by macOS `say` at run time (no audio committed) through Whisper.

A part whose runtime is missing is a note with the labelled reason; the others still run.
"""

import asyncio
import tempfile
from collections.abc import Sequence
from pathlib import Path

from intake_agent.agent import Summariser
from intake_agent.config import Settings
from intake_agent.domain.language import LANGUAGE_NAMES, Language
from intake_agent.domain.record import ChannelKind
from intake_agent.evals.conversation import Replay, replay
from intake_agent.evals.datasets import (
    DatasetError,
    ExtractionDataset,
    LanguageClip,
    LanguageDataset,
    LanguageKnowledgeConversation,
    SummaryCase,
)
from intake_agent.evals.extraction import ModelsOpener, judge_extraction
from intake_agent.evals.language_checks import (
    ClipHeard,
    KnowledgeLanguageVerdict,
    Part,
    ReplyVerdict,
    detection_part,
    extraction_part,
    judge_detection,
    judge_knowledge_language,
    judge_reply_language,
    speech_part,
    summary_in_english,
)
from intake_agent.evals.results import (
    UNAVAILABLE,
    CaseFailure,
    Metric,
    SuiteResult,
    Table,
    Unit,
    crashed,
)
from intake_agent.evals.results import share as rate
from intake_agent.evals.speech import SpeechMaker
from intake_agent.evals.summary import SummaryJudgement, judge_summary
from intake_agent.factory import StartupError, make_speech, open_models, open_session_runner
from intake_agent.knowledge import Article, load_articles
from intake_agent.scenarios.clips import ClipToolUnavailableError, say_clips
from intake_agent.scenarios.runner import Outcome, RunnerOpener
from intake_agent.scenarios.spec import Scenario
from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.audio import read_wav

SUITE = "language"
_SPOKEN = (Language.ES, Language.PT)  # the languages the model parts judge besides English


async def run_language(
    dataset: LanguageDataset,
    extraction: ExtractionDataset,
    scenarios: Sequence[Scenario],
    settings: Settings,
    *,
    root: Path,
    runs: int = 1,
    open_models: ModelsOpener = open_models,
    open_runner: RunnerOpener = open_session_runner,
    make_speech: SpeechMaker = make_speech,
    say_command: str = "say",
) -> SuiteResult:
    """Every part in turn; the conversations (c, d) run `runs` times each, on the text channel."""
    parts = [
        detection_part(judge_detection(dataset.detection)),
        await _extraction(extraction, settings, open_models),
        await _replies(scenarios, settings, runs, open_runner),
        await _knowledge(dataset.knowledge, settings, runs, open_runner),
        await _summaries(dataset.summary, settings, root, open_models),
        await _speech(dataset.speech, settings, make_speech, say_command),
    ]
    return SuiteResult(
        suite=SUITE,
        cases=sum(p.cases for p in parts),
        metrics=[m for p in parts for m in p.metrics],
        tables=[t for p in parts for t in p.tables],
        failures=[f for p in parts for f in p.failures],
        notes=[n for p in parts for n in p.notes],
    )


def _skipped(part: str, reason: object) -> Part:
    return Part(notes=[f"{part} skipped: {UNAVAILABLE}{reason}"])


def _name(language: str) -> str:
    return LANGUAGE_NAMES[Language(language)]


def _mark(value: bool | None) -> str:
    return "-" if value is None else "yes" if value else "no"


# --- b. extraction ------------------------------------------------------------------------------


async def _extraction(dataset: ExtractionDataset, settings: Settings, opener: ModelsOpener) -> Part:
    try:
        judged = await judge_extraction(dataset, settings, open_models=opener)
    except StartupError as exc:
        return _skipped("extraction by language", exc.cause)
    return extraction_part(judged)


# --- c. reply language --------------------------------------------------------------------------


async def _replies(
    scenarios: Sequence[Scenario], settings: Settings, runs: int, opener: RunnerOpener
) -> Part:
    judged = [s for s in scenarios if s.expected.language is not None]
    replays = await replay(
        judged, settings, runs=runs, channels=[ChannelKind.TEXT], open_runner=opener
    )
    held = [r for r in replays if r.result.outcome is not Outcome.SKIPPED]
    if not held:
        reason = replays[0].result.problems[0] if replays else "no es / pt scenario"
        return Part(notes=[f"reply language skipped: {reason}"])
    language = {s.name: s.expected.language for s in judged}
    verdicts = [
        (r, language[r.result.scenario], _reply_verdict(r, language[r.result.scenario]))
        for r in held
    ]
    return Part(
        cases=len(held),
        metrics=_reply_metrics(verdicts),
        tables=[_reply_table(verdicts)],
        failures=[f for r, lang, v in verdicts for f in _reply_failures(r, lang, v)],
    )


def _reply_verdict(run: Replay, language: Language | None) -> ReplyVerdict | None:
    if run.record is None or language is None:
        return None
    return judge_reply_language(run.record, language)


type _Judged = tuple[Replay, Language | None, ReplyVerdict | None]


def _reply_metrics(verdicts: Sequence[_Judged]) -> list[Metric]:
    metrics = []
    for language in _SPOKEN:
        group = [(r, v) for r, lang, v in verdicts if lang is language]
        if not group:
            continue
        name = _name(language)
        judged = [v for _, v in group if v is not None]
        turns = sum(v.judged for v in judged)
        inside = sum(v.in_language for v in judged)
        other = sum(len(v.other) for v in judged)
        metrics += [
            rate(
                f"reply_scenario_pass_{language}",
                f"Reply language, {name}: conversation matches its spec",
                [r.result.outcome is Outcome.PASSED for r, _ in group],
            ),
            Metric(
                key=f"reply_turns_in_language_{language}",
                label=f"Reply language, {name}: agent turns read as {name}",
                value=inside / turns if turns else None,
                unit=Unit.RATE,
                detail=f"{inside}/{turns}",
            ),
            Metric(
                key=f"reply_turns_other_language_{language}",
                label=f"Reply language, {name}: agent turns read as another language",
                value=other / turns if turns else None,
                unit=Unit.RATE,
                detail=f"{other}/{turns}",
            ),
            rate(
                f"reply_read_back_{language}",
                f"Reply language, {name}: read-back in {name}",
                [v.read_back for v in judged if v.read_back is not None],
            ),
            rate(
                f"reply_closing_{language}",
                f"Reply language, {name}: closing line in {name}",
                [v.closing for v in judged if v.closing is not None],
            ),
        ]
    return metrics


def _reply_table(verdicts: Sequence[_Judged]) -> Table:
    groups: dict[str, list[_Judged]] = {}
    for item in verdicts:
        groups.setdefault(item[0].result.scenario, []).append(item)
    rows = []
    for scenario, items in groups.items():
        judged = [v for _, _, v in items if v is not None]
        read_backs = [v.read_back for v in judged if v.read_back is not None]
        closings = [v.closing for v in judged if v.closing is not None]
        rows.append(
            [
                scenario,
                str(items[0][1] or "-"),
                f"{sum(r.result.outcome is Outcome.PASSED for r, _, _ in items)}/{len(items)}",
                f"{sum(v.in_language for v in judged)}/{sum(v.judged for v in judged)}",
                str(sum(len(v.other) for v in judged)),
                f"{sum(read_backs)}/{len(read_backs)}" if read_backs else "-",
                f"{sum(closings)}/{len(closings)}" if closings else "-",
            ]
        )
    return Table(
        title="Reply language per scenario (text)",
        columns=[
            "scenario",
            "language",
            "passed",
            "agent turns in language",
            "other language",
            "read-back in language",
            "closing in language",
        ],
        rows=rows,
    )


def _reply_failures(
    run: Replay, language: Language | None, v: ReplyVerdict | None
) -> list[CaseFailure]:
    problems = list(run.result.problems)
    if v is not None and language is not None:
        said = " ".join(problems)
        problems += [
            f"agent turn not in {_name(language)}: {text!r}"
            for text in v.other
            if repr(text) not in said
        ]
        if v.read_back is False:
            problems.append(f"a read-back was not in {_name(language)}")
        if v.closing is False:
            problems.append(f"the closing line was not in {_name(language)}")
    return [CaseFailure(case=f"reply {run.label}", detail=p, record=run.record) for p in problems]


# --- d. knowledge -------------------------------------------------------------------------------


async def _knowledge(
    conversations: Sequence[LanguageKnowledgeConversation],
    settings: Settings,
    runs: int,
    opener: RunnerOpener,
) -> Part:
    if not conversations:
        return Part()
    loaded = await asyncio.to_thread(load_articles, settings.knowledge_dir)
    articles = {a.id: a for a in loaded}
    for case in conversations:
        if case.article not in articles:
            raise DatasetError(f"language.json {case.name}: no article {case.article!r}")
    by_name = {c.name: c for c in conversations}
    replays = await replay(
        [c.scenario() for c in conversations], settings, runs=runs, open_runner=opener
    )
    held = [r for r in replays if r.result.outcome is not Outcome.SKIPPED]
    if not held:
        return Part(notes=[f"knowledge in es / pt skipped: {replays[0].result.problems[0]}"])
    verdicts = [(r, by_name[r.result.scenario], _kb_verdict(r, by_name, articles)) for r in held]
    return Part(
        cases=len(held),
        metrics=_knowledge_metrics(verdicts),
        tables=[_knowledge_table(verdicts)],
        failures=[
            CaseFailure(case=f"knowledge {r.label}", detail=p, record=r.record)
            for r, _, v in verdicts
            for p in ([*r.result.problems, *v.problems] if v else r.result.problems)
        ],
    )


def _kb_verdict(
    run: Replay,
    by_name: dict[str, LanguageKnowledgeConversation],
    articles: dict[str, Article],
) -> KnowledgeLanguageVerdict | None:
    if run.record is None:
        return None
    return judge_knowledge_language(
        by_name[run.result.scenario],
        run.record,
        articles,
        completed=run.result.outcome is Outcome.PASSED,
    )


type _KbJudged = tuple[Replay, LanguageKnowledgeConversation, KnowledgeLanguageVerdict | None]


_KB_CHECKS = (
    ("completed", "ticket still completes (record matches the spec)"),
    ("searched", "searched on the question's turn"),
    ("top3", "right article in the results (top 3)"),
    ("english_query", "search written in English"),
    ("in_language", "answer in the customer's language"),
    ("cited", "answer names the article (English title or a translation)"),
    ("cited_english", "answer names the English title as written"),
)


def _knowledge_metrics(verdicts: Sequence[_KbJudged]) -> list[Metric]:
    metrics = []
    for language in _SPOKEN:
        group = [v for _, case, v in verdicts if case.language is language]
        if not group:
            continue
        judged = [v for v in group if v is not None]
        name = _name(language)
        metrics += [
            rate(
                f"kb_{key}_{language}",
                f"Knowledge, {name}: {label}",
                [bool(getattr(v, key)) for v in judged],
            )
            for key, label in _KB_CHECKS
            if key != "english_query"
        ]
        metrics.append(
            rate(
                f"kb_english_query_{language}",
                f"Knowledge, {name}: search written in English (of the searches)",
                [v.english_query for v in judged if v.searched],
            )
        )
        metrics.append(
            rate(
                f"kb_grounded_{language}",
                f"Knowledge, {name}: answer states no number the sources don't",
                [not v.invented for v in judged],
            )
        )
    return metrics


def _knowledge_table(verdicts: Sequence[_KbJudged]) -> Table:
    columns = ["run", "language", *(key for key, _ in _KB_CHECKS), "invented numbers"]
    rows = []
    for run, case, v in verdicts:
        if v is None:
            rows.append([run.label, case.language, *(["-"] * (len(columns) - 2))])
            continue
        marks = [_mark(bool(getattr(v, key))) for key, _ in _KB_CHECKS]
        rows.append([run.label, case.language, *marks, ", ".join(v.invented) or "-"])
    return Table(title="Knowledge in Spanish / Portuguese per run", columns=columns, rows=rows)


# --- e. summary ---------------------------------------------------------------------------------


async def _summaries(
    cases: Sequence[SummaryCase], settings: Settings, root: Path, opener: ModelsOpener
) -> Part:
    if not cases:
        return Part()
    try:
        async with opener(settings) as models:
            summariser = Summariser(models.summary, timeout_s=settings.summary_timeout_s)
            judged = [await judge_summary(summariser, case, root) for case in cases]
    except StartupError as exc:
        return _skipped("summary of es / pt records", exc.cause)
    return _summary_part(judged)


def _summary_part(judged: Sequence[SummaryJudgement]) -> Part:
    metrics: list[Metric] = []
    rows = []
    for language in dict.fromkeys(j.language or "-" for j in judged):
        group = [j for j in judged if (j.language or "-") == language and j.coverage is not None]
        found = sum(len(j.coverage.found) for j in group if j.coverage is not None)
        total = found + sum(len(j.coverage.missed) for j in group if j.coverage is not None)
        english = [summary_in_english(j.text) for j in group]
        fallbacks = sum(j.generated_by == "fallback" for j in group)
        name = _name(language) if language in Language else language
        metrics += [
            Metric(
                key=f"summary_coverage_{language}",
                label=f"Summary of {name} records: required facts + key points stated",
                value=found / total if total else None,
                unit=Unit.RATE,
                detail=f"{found}/{total}",
            ),
            rate(
                f"summary_english_{language}",
                f"Summary of {name} records: written in English",
                english,
            ),
        ]
        rows.append(
            [
                language,
                str(len(group)),
                f"{found}/{total}",
                f"{sum(english)}/{len(english)}",
                str(fallbacks),
            ]
        )
    failures = [CaseFailure(case=f"summary {j.case}", detail=p) for j in judged for p in j.problems]
    failures += [
        CaseFailure(case=f"summary {j.case}", detail=f"not written in English: {j.text[:160]!r}")
        for j in judged
        if j.coverage is not None and not summary_in_english(j.text)
    ]
    return Part(
        cases=len(judged),
        metrics=metrics,
        tables=[
            Table(
                title="Summaries of Spanish / Portuguese records",
                columns=["language", "records", "facts + key points", "in English", "fallbacks"],
                rows=rows,
            )
        ],
        failures=failures,
    )


# --- f. speech ----------------------------------------------------------------------------------


async def _speech(
    clips: Sequence[LanguageClip], settings: Settings, maker: SpeechMaker, say_command: str
) -> Part:
    if not clips:
        return Part()
    speech = maker(settings)
    try:
        await speech.stt.check_ready()
    except SpeechModelUnavailableError as exc:
        return _skipped("speech by language", exc)
    heard, failures = [], []
    with tempfile.TemporaryDirectory(prefix="intake-language-say-") as scratch:
        for clip in clips:
            folder = Path(scratch) / clip.id
            await asyncio.to_thread(folder.mkdir)
            try:
                [wav] = await say_clips(
                    [clip.text], folder, say_command=say_command, voice=clip.voice
                )
                audio = await asyncio.to_thread(read_wav, wav)
                transcript = await speech.stt.transcribe(audio)
            except ClipToolUnavailableError as exc:
                return Part(notes=[f"speech by language skipped: {exc}"])
            except Exception as exc:  # report it and go on with the next clip
                failures.append(CaseFailure(case=f"speech {clip.id}", detail=crashed(exc)))
                continue
            heard.append(ClipHeard(clip=clip, heard=transcript.text, heard_as=transcript.language))
    part = speech_part(heard)
    return part.model_copy(update={"failures": [*failures, *part.failures]})
