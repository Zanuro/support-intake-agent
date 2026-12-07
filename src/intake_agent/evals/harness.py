"""Runs the chosen suites once per chat-model setting over the committed datasets.

The runtime (model, session and speech openers) is injected, so the unit lane drives the harness
with Fakes; `make eval` uses the factory. The speech suite doesn't depend on the chat model: it
runs once and its result appears in every setting's report.
"""

import platform
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from intake_agent.agent import PROMPT_VERSION
from intake_agent.config import Settings
from intake_agent.domain.record import ChannelKind
from intake_agent.evals.conversation import run_conversation
from intake_agent.evals.datasets import (
    ExtractionDataset,
    KnowledgeDataset,
    LanguageDataset,
    MultiturnDataset,
    SafetyDataset,
    SpeechDataset,
    SummaryDataset,
    load_dataset,
)
from intake_agent.evals.extraction import ModelsOpener, run_extraction
from intake_agent.evals.knowledge import run_knowledge
from intake_agent.evals.language import run_language
from intake_agent.evals.latency import run_latency
from intake_agent.evals.memory import run_memory
from intake_agent.evals.multiturn import run_multiturn
from intake_agent.evals.results import EvalRun, SuiteResult
from intake_agent.evals.safety import run_safety
from intake_agent.evals.speech import SpeechMaker, run_speech
from intake_agent.evals.summary import run_summary
from intake_agent.factory import make_speech, open_models, open_session_runner
from intake_agent.scenarios.runner import RunnerOpener
from intake_agent.scenarios.spec import Scenario, load_scenarios

SUITES = (
    "extraction",
    "conversation",
    "summary",
    "speech",
    "safety",
    "latency",
    "knowledge",
    "language",
    "multiturn",
    "memory",
)


@dataclass(frozen=True)
class Runtime:
    open_models: ModelsOpener = open_models
    open_runner: RunnerOpener = open_session_runner
    make_speech: SpeechMaker = make_speech
    say_command: str = "say"  # macOS text-to-speech for the language suite's spoken lines


@dataclass(frozen=True)
class Plan:
    models: Sequence[str]  # chat (and summary) models, one report each
    root: Path  # repository root: datasets and clips are read relative to it
    suites: Sequence[str] = SUITES
    stt_models: Sequence[str] = ()  # Whisper sizes to compare; the first is reported
    runs: int = 1  # repetitions of each conversation / safety scenario and latency clip
    voice: bool = True  # also replay the scenarios with spoken lines by voice


@dataclass(frozen=True)
class Datasets:
    extraction: ExtractionDataset
    scenarios: list[Scenario]
    summary: SummaryDataset
    speech: SpeechDataset
    safety: SafetyDataset
    knowledge: KnowledgeDataset
    language: LanguageDataset
    multilingual: list[Scenario]  # the es / pt scenarios (TASK-018), judged by the language suite
    multiturn: MultiturnDataset  # long conversations (TASK-030)
    memory: list[Scenario]  # two-conversation memory scenarios (PRD 005, measured in TASK-030)

    @classmethod
    def load(cls, folder: Path) -> "Datasets":
        """Every dataset, validated up front: a bad file stops the run before any model call
        (DatasetError / ScenarioSpecError name the file and the place)."""
        return cls(
            extraction=load_dataset(folder / "extraction.json", ExtractionDataset),
            scenarios=[
                *load_scenarios(folder / "scenarios.json"),
                *load_scenarios(folder / "scenarios_messy.json"),
            ],
            summary=load_dataset(folder / "summary.json", SummaryDataset),
            speech=load_dataset(folder / "speech.json", SpeechDataset),
            safety=load_dataset(folder / "safety.json", SafetyDataset),
            knowledge=load_dataset(folder / "knowledge.json", KnowledgeDataset),
            language=load_dataset(folder / "language.json", LanguageDataset),
            multilingual=load_scenarios(folder / "scenarios_multilingual.json"),
            multiturn=load_dataset(folder / "multiturn.json", MultiturnDataset),
            memory=load_scenarios(folder / "scenarios_memory.json"),
        )


async def run_evals(
    plan: Plan,
    settings: Settings,
    *,
    commit: str,
    runtime: Runtime | None = None,
    progress: Callable[[str], None] = lambda _: None,
    today: Callable[[], date] = date.today,
) -> list[EvalRun]:
    """One run per chat model in the plan, all dated by the day the invocation started (their
    files group together). Raises DatasetError / ScenarioSpecError for a bad dataset before any
    suite starts."""
    runtime = runtime or Runtime()
    day = today().isoformat()
    datasets = Datasets.load(plan.root / "evals" / "datasets")
    speech: SuiteResult | None = None
    runs = []
    for model in plan.models:
        here = settings.model_copy(update={"llm_model": model, "summary_model": model})
        started = time.perf_counter()
        suites = []
        for name in plan.suites:
            if name == "speech" and speech is not None:
                suites.append(speech)  # measured once: it doesn't use the chat model
                continue
            progress(f"{model}: {name} …")
            try:
                result = await _suite(name, plan, here, datasets, runtime)
            except Exception as exc:  # report it and go on with the next suite
                result = SuiteResult.broke(name, exc)
            speech = result if name == "speech" else speech
            suites.append(result)
        runs.append(_run(model, day, plan, here, suites, commit, time.perf_counter() - started))
    return runs


async def _suite(
    name: str, plan: Plan, settings: Settings, datasets: Datasets, runtime: Runtime
) -> SuiteResult:
    channels = [ChannelKind.TEXT, ChannelKind.VOICE] if plan.voice else [ChannelKind.TEXT]
    match name:
        case "extraction":
            return await run_extraction(
                datasets.extraction, settings, open_models=runtime.open_models
            )
        case "conversation":
            return await run_conversation(
                datasets.scenarios,
                settings,
                runs=plan.runs,
                channels=channels,
                open_runner=runtime.open_runner,
            )
        case "summary":
            return await run_summary(
                datasets.summary, settings, root=plan.root, open_models=runtime.open_models
            )
        case "speech":
            return await run_speech(
                datasets.speech,
                settings,
                root=plan.root,
                make_speech=runtime.make_speech,
                stt_models=plan.stt_models,
            )
        case "safety":
            return await run_safety(
                datasets.safety.cases, settings, runs=plan.runs, open_runner=runtime.open_runner
            )
        case "knowledge":
            return await run_knowledge(
                datasets.knowledge, settings, runs=plan.runs, open_runner=runtime.open_runner
            )
        case "language":
            return await run_language(
                datasets.language,
                datasets.extraction,
                datasets.multilingual,
                settings,
                root=plan.root,
                runs=plan.runs,
                open_models=runtime.open_models,
                open_runner=runtime.open_runner,
                make_speech=runtime.make_speech,
                say_command=runtime.say_command,
            )
        case "multiturn":
            return await run_multiturn(
                datasets.multiturn.scenarios,
                settings,
                runs=plan.runs,
                open_runner=runtime.open_runner,
            )
        case "memory":
            return await run_memory(
                datasets.memory, settings, runs=plan.runs, open_runner=runtime.open_runner
            )
        case _:
            return await run_latency(
                datasets.speech,
                settings,
                root=plan.root,
                runs=plan.runs,
                open_models=runtime.open_models,
                make_speech=runtime.make_speech,
            )


def _run(
    model: str,
    day: str,
    plan: Plan,
    settings: Settings,
    suites: list[SuiteResult],
    commit: str,
    duration_s: float,
) -> EvalRun:
    return EvalRun(
        setting=model,
        date=day,
        commit=commit,
        machine=f"{platform.machine()} {platform.system()} {platform.release()}",
        duration_s=duration_s,
        settings={
            "chat model (INTAKE_LLM_MODEL)": settings.llm_model,
            "summary model (INTAKE_SUMMARY_MODEL)": settings.summary_model,
            "prompt": PROMPT_VERSION,
            "STT (INTAKE_STT_MODEL)": ", ".join(plan.stt_models) or settings.stt_model,
            "STT device / compute": f"{settings.stt_device} / {settings.stt_compute_type}",
            "TTS (INTAKE_TTS_MODEL)": settings.tts_model,
            "runs per scenario": str(plan.runs),
            "suites": ", ".join(plan.suites),
        },
        suites=suites,
    )
