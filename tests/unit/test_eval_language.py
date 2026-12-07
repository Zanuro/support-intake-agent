"""The language suite (TASK-030): the committed language data, and each part run through the real
ports (offline Fakes here) and reported per language; a missing runtime skips only its part."""

import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from intake_agent.config import Settings
from intake_agent.evals.datasets import (
    SHORT,
    ExtractionDataset,
    LanguageDataset,
    load_dataset,
)
from intake_agent.evals.language import run_language
from intake_agent.factory import Speech, StartupError
from intake_agent.llm import ChatModelUnavailableError
from intake_agent.scenarios.spec import load_scenarios
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech
from intake_agent.speech.port import Transcript, TranscriptionFailedError

ROOT = Path(__file__).parents[2]
DATASETS = ROOT / "evals" / "datasets"


def committed():
    return load_dataset(DATASETS / "language.json", LanguageDataset)


def test_the_committed_detection_data_covers_every_language_and_the_hard_turns():
    detection = committed().detection

    assert len(detection) >= 60
    labels = [case.label for case in detection]
    assert all(labels.count(language) >= 15 for language in ("en", "es", "pt"))
    assert labels.count(None) >= 8  # order number / email only: must never switch the language
    tags = {tag for case in detection for tag in case.tags}
    assert {SHORT, "id_only", "email_only", "mixed", "no_accents", "typo", "voice"} <= tags


def test_the_committed_model_parts_cover_spanish_and_portuguese():
    data = committed()
    extraction = load_dataset(DATASETS / "extraction.json", ExtractionDataset)
    multilingual = load_scenarios(DATASETS / "scenarios_multilingual.json")

    assert sum(c.language == "es" for c in extraction.cases) >= 14
    assert sum(c.language == "pt" for c in extraction.cases) >= 14
    assert all(s.expected.language in ("es", "pt") for s in multilingual)
    assert [c.language for c in data.knowledge].count("es") >= 6
    assert [c.language for c in data.knowledge].count("pt") >= 6
    for case in data.summary:
        assert (ROOT / case.record).is_file(), case.record
    assert {c.language for c in data.speech} == {"en", "es", "pt"}


def small(**parts):
    data = committed()
    return LanguageDataset.model_validate(
        {
            "version": 1,
            "detection": [c.model_dump() for c in data.detection[:3]],
            "knowledge": [c.model_dump() for c in data.knowledge[:1]],
            "summary": [c.model_dump(mode="json") for c in data.summary[:1]],
            "speech": [c.model_dump() for c in data.speech[:1]],
            **parts,
        }
    )


def extraction():
    full = load_dataset(DATASETS / "extraction.json", ExtractionDataset)
    picked = [c for c in full.cases if c.id in {"order_typed", "es_order_typed", "pt_order_typed"}]
    return ExtractionDataset(version=1, cases=picked)


def ollama_down():
    @asynccontextmanager
    async def opener(settings):
        raise StartupError(ChatModelUnavailableError("Ollama is not running. Fix: `ollama serve`"))
        yield  # an async generator, like the real one

    return opener


def fake_speech(*heard):
    def make(settings):
        return Speech(stt=FakeSpeechToText(list(heard)), tts=FakeTextToSpeech())

    return make


def offline(tmp_path):
    return Settings(use_fakes=True, data_dir=tmp_path / "unused", fallback_data_dir=tmp_path / "f")


async def test_without_ollama_detection_still_runs_and_every_model_part_is_a_labelled_note(
    tmp_path,
):
    scenarios = load_scenarios(DATASETS / "scenarios_multilingual.json")[:1]

    result = await run_language(
        small(),
        extraction(),
        scenarios,
        offline(tmp_path),
        root=ROOT,
        open_models=ollama_down(),
        open_runner=ollama_down(),
        make_speech=fake_speech(),
        say_command="no-such-say-tool",
    )

    assert result.suite == "language" and result.status == "ran"
    assert result.metric("detection_turn_accuracy").detail == "3/3"
    notes = " | ".join(result.notes)
    for part in ("extraction", "reply language", "knowledge", "summary"):
        assert part in notes
    assert notes.count("Ollama is not running") == 4
    assert "need macOS `say`" in notes  # Linux / Docker: no spoken lines, a reason instead


def fake_say(tmp_path):
    """Stands in for macOS `say`: copies a committed clip to the `-o` path it is given."""
    clip = ROOT / "evals" / "datasets" / "audio" / "order_es.wav"
    script = tmp_path / "fake-say"
    script.write_text(
        '#!/bin/sh\nwhile [ "$#" -gt 0 ]; do\n  if [ "$1" = "-o" ]; then cp '
        f'"{clip}" "$2"; fi\n  shift\ndone\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script)


async def test_offline_every_part_reports_per_language_through_the_real_session(tmp_path):
    scenarios = load_scenarios(DATASETS / "scenarios_multilingual.json")[:1]  # es_happy_path
    data = small()
    heard = Transcript(
        text=data.speech[0].text,
        language=data.speech[0].language,
        duration_s=2,
        confidence=0.9,
        low_confidence=False,
    )

    result = await run_language(
        data,
        extraction(),
        scenarios,
        offline(tmp_path),
        root=ROOT,
        make_speech=fake_speech(heard),
        say_command=fake_say(tmp_path),
    )

    keys = {m.key for m in result.metrics}
    assert {"extraction_f1_en", "extraction_f1_es", "extraction_f1_pt"} <= keys
    assert {"reply_scenario_pass_es", "reply_turns_in_language_es", "reply_closing_es"} <= keys
    assert "kb_searched_es" in keys
    assert "summary_english_es" in keys
    assert result.metric(f"speech_language_id_{data.speech[0].language}").detail == "1/1"
    titles = [t.title for t in result.tables]
    assert "Reply language per scenario (text)" in titles
    assert "Knowledge in Spanish / Portuguese per run" in titles
    assert result.notes == []


async def test_a_spoken_line_that_breaks_is_a_failure_and_the_other_lines_still_run(tmp_path):
    data = committed()
    two = small(detection=[c.model_dump() for c in data.detection[:1]], knowledge=[], summary=[])
    two = two.model_copy(update={"speech": data.speech[:2]})
    copied = tmp_path / "repo"
    shutil.copytree(ROOT / "evals", copied / "evals")

    result = await run_language(
        two,
        ExtractionDataset(version=1, cases=extraction().cases[:1]),
        [],
        offline(tmp_path),
        root=copied,
        make_speech=fake_speech(TranscriptionFailedError("whisper exploded")),
        say_command=fake_say(tmp_path),
    )

    speech_failures = [f for f in result.failures if f.case.startswith("speech ")]
    assert speech_failures[0].detail == "crashed: TranscriptionFailedError: whisper exploded"
    assert result.find(f"speech_wer_{data.speech[1].language}") is not None
