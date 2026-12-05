"""The latency suite times each stage of a voice turn (STT → agent turn → TTS) on this machine
and reports p50/p95 per stage."""

from pathlib import Path

from intake_agent.config import Settings
from intake_agent.evals.datasets import SpeechDataset
from intake_agent.evals.latency import run_latency
from intake_agent.factory import Speech
from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

ROOT = Path(__file__).parents[2]
CLIPS = SpeechDataset.model_validate(
    {
        "version": 1,
        "clips": [
            {
                "id": "a",
                "file": "evals/datasets/audio/order_spelled_en.wav",
                "language": "en",
                "text": "Hi, my order number is NG-482913.",
            },
            {
                "id": "b",
                "file": "evals/datasets/audio/yes_correct_en.wav",
                "language": "en",
                "text": "Yes, that is correct.",
            },
        ],
    }
)


async def test_every_stage_of_a_voice_turn_gets_its_percentiles_per_run():
    def make_speech(settings):
        heard = ["Hi, my order number is NG-482913.", "Yes, that is correct."] * 2
        return Speech(stt=FakeSpeechToText(heard), tts=FakeTextToSpeech())

    result = await run_latency(
        CLIPS, Settings(use_fakes=True), root=ROOT, runs=2, make_speech=make_speech
    )

    [stages] = result.tables
    assert stages.columns == ["stage", "n", "p50", "p95", "mean"]
    counts = {row[0]: row[1] for row in stages.rows}
    assert counts["STT per utterance"] == counts["TTS per reply"] == "4"
    assert counts["Agent turn (all LLM calls)"] == counts["Voice turn (STT + turn + TTS)"] == "4"
    assert int(counts["LLM per call"]) >= 4
    assert result.metric("turn_p50_ms").value is not None
    assert result.metric("voice_turn_p50_ms").value is not None


async def test_without_speech_models_the_agent_turns_are_still_timed_and_the_gap_is_labelled():
    missing = SpeechModelUnavailableError("Kokoro weights missing. Fix: run online once")

    def make_speech(settings):
        return Speech(stt=FakeSpeechToText(), tts=FakeTextToSpeech(unavailable=missing))

    result = await run_latency(CLIPS, Settings(use_fakes=True), root=ROOT, make_speech=make_speech)

    counts = {row[0]: row[1] for row in result.tables[0].rows}
    assert counts["Agent turn (all LLM calls)"] == "2"
    assert counts["STT per utterance"] == counts["Voice turn (STT + turn + TTS)"] == "0"
    assert result.notes == [
        "STT, TTS and voice turns not measured: local model runtime unavailable — "
        "Kokoro weights missing. Fix: run online once"
    ]
