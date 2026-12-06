"""The harness runs the chosen suites per chat-model setting over the committed datasets; a
missing runtime skips only the suites that need it."""

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from intake_agent.config import Settings
from intake_agent.evals.harness import Plan, Runtime, run_evals
from intake_agent.factory import Speech, StartupError
from intake_agent.llm import ChatModelUnavailableError
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

ROOT = Path(__file__).parents[2]


def ollama_down():
    down = StartupError(ChatModelUnavailableError("Ollama is not running. Fix: `ollama serve`"))

    @asynccontextmanager
    async def opener(settings):
        raise down
        yield  # an async generator, like the real one

    return opener


def fake_speech(settings):
    return Speech(stt=FakeSpeechToText(), tts=FakeTextToSpeech())


async def test_without_ollama_the_llm_suites_skip_with_a_label_and_the_speech_suite_still_runs(
    tmp_path,
):
    runtime = Runtime(open_models=ollama_down(), open_runner=ollama_down(), make_speech=fake_speech)
    plan = Plan(models=["qwen3:8b"], root=ROOT, voice=False)

    [run] = await run_evals(plan, Settings(data_dir=tmp_path), runtime=runtime, commit="abc")

    assert [s.suite for s in run.suites] == [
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
    ]
    skipped = {s.suite: s.skip_reason or "" for s in run.suites if s.status == "skipped"}
    assert set(skipped) == {
        "extraction",
        "conversation",
        "summary",
        "safety",
        "latency",
        "multiturn",
        "memory",
    }
    assert all("Ollama is not running" in reason for reason in skipped.values())
    statuses = {s.suite: s.status for s in run.suites}
    assert statuses["speech"] == "ran"
    knowledge = run.suite("knowledge")  # retrieval needs no model; its conversations skip
    assert knowledge is not None and knowledge.status == "ran"
    assert knowledge.metric("retrieval_hit_at_3").value is not None
    assert "Ollama is not running" in knowledge.notes[0]
    language = run.suite("language")  # detection is pure code; the model parts are notes
    assert language is not None and language.status == "ran"
    assert language.metric("detection_turn_accuracy").value is not None
    assert any("Ollama is not running" in note for note in language.notes)
    assert run.setting == "qwen3:8b" and run.commit == "abc"


async def test_a_suite_that_crashes_is_reported_with_the_error_and_the_next_suites_still_run(
    tmp_path,
):
    def broken_speech(settings):
        raise RuntimeError("onnxruntime exploded")

    runtime = Runtime(
        open_models=ollama_down(), open_runner=ollama_down(), make_speech=broken_speech
    )
    plan = Plan(models=["qwen3:8b"], root=ROOT, suites=["speech", "extraction"], voice=False)

    [run] = await run_evals(plan, Settings(data_dir=tmp_path), runtime=runtime, commit="abc")

    speech, extraction = run.suites
    assert speech.status == "crashed"
    assert speech.skip_reason == "crashed: RuntimeError: onnxruntime exploded"
    assert extraction.status == "skipped"


async def test_every_model_of_one_invocation_carries_its_start_date_even_past_midnight(tmp_path):
    days = iter([date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 6)])
    runtime = Runtime(open_models=ollama_down(), open_runner=ollama_down(), make_speech=fake_speech)
    plan = Plan(models=["qwen3:8b", "qwen3:4b"], root=ROOT, suites=["extraction"], voice=False)

    runs = await run_evals(
        plan, Settings(data_dir=tmp_path), runtime=runtime, commit="abc", today=lambda: next(days)
    )

    assert [run.date for run in runs] == ["2026-12-05", "2026-12-05"]
