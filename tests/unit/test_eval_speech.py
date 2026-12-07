"""The speech suite runs the committed clips through the recogniser (WER, order-number exact
match, language) and critical values through voice → recogniser (round trip)."""

from pathlib import Path

from intake_agent.config import Settings
from intake_agent.evals.datasets import SpeechDataset
from intake_agent.evals.speech import run_speech
from intake_agent.factory import Speech
from intake_agent.speech import SpeechModelUnavailableError, Transcript
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

ROOT = Path(__file__).parents[2]
DATASET = SpeechDataset.model_validate(
    {
        "version": 1,
        "clips": [
            {
                "id": "order",
                "file": "evals/datasets/audio/order_spelled_en.wav",
                "language": "en",
                "text": "Hi, my order number is NG-482913.",
                "order_number": "NG-482913",
            },
            {
                "id": "yes",
                "file": "evals/datasets/audio/yes_correct_en.wav",
                "language": "en",
                "text": "Yes, that is correct.",
            },
        ],
        "round_trip": [{"id": "rt", "kind": "order_number", "value": "NG-264810"}],
    }
)


def heard(text, language="en", confidence=0.9):
    return Transcript(
        text=text,
        language=language,
        duration_s=1.0,
        confidence=confidence,
        low_confidence=confidence < 0.4,
    )


def speech_hearing(*transcripts):
    def make_speech(settings):
        return Speech(stt=FakeSpeechToText(list(transcripts)), tts=FakeTextToSpeech())

    return make_speech


async def test_wer_order_number_match_and_round_trip_come_from_what_the_recogniser_heard():
    make = speech_hearing(
        heard("Hi, my order number is N G 4 8 2 9 1 3."),  # WER 0, order exact
        heard("Yes, that is correct.", confidence=0.5),
        heard("Your order number is NG 264,810."),  # round trip heard back
    )

    result = await run_speech(DATASET, Settings(), root=ROOT, make_speech=make)

    assert result.status == "ran" and result.cases == 3
    assert result.metric("wer").value == 0.0
    assert result.metric("order_exact_rate").detail == "1/1"
    assert result.metric("order_digits_rate").detail == "1/1"
    assert result.metric("round_trip_rate").detail == "1/1"
    assert result.metric("mean_confidence").value == 0.7


async def test_a_missing_speech_model_skips_the_suite_with_its_labelled_fix():
    missing = SpeechModelUnavailableError("Whisper small is not downloaded. Fix: run online once")

    def make_speech(settings):
        return Speech(stt=FakeSpeechToText(unavailable=missing), tts=FakeTextToSpeech())

    result = await run_speech(DATASET, Settings(), root=ROOT, make_speech=make_speech)

    assert result.status == "skipped"
    assert result.skip_reason == (
        "local model runtime unavailable — Whisper small is not downloaded. Fix: run online once"
    )


async def test_several_whisper_sizes_give_a_comparison_table_and_a_missing_size_is_labelled():
    def make_speech(settings):
        if settings.stt_model == "base":
            missing = SpeechModelUnavailableError("base not downloaded")
            return Speech(stt=FakeSpeechToText(unavailable=missing), tts=FakeTextToSpeech())
        return speech_hearing(
            heard("Hi, my order number is NG-482913."),
            heard("Yes, that is correct."),
            heard("Your order number is NG-264810."),
        )(settings)

    result = await run_speech(
        DATASET, Settings(), root=ROOT, make_speech=make_speech, stt_models=["small", "base"]
    )

    comparison = next(t for t in result.tables if t.title == "Whisper model comparison")
    assert comparison.columns == ["metric", "small", "base"]
    assert ["STT word error rate (all clips)", "0%", "skipped: base not downloaded"] in (
        comparison.rows
    )


async def test_a_clip_that_cannot_be_read_is_a_recorded_failure_and_the_others_still_run():
    broken = DATASET.model_copy(
        update={
            "clips": [
                DATASET.clips[0].model_copy(update={"id": "not_audio", "file": Path("README.md")}),
                DATASET.clips[1],
            ],
            "round_trip": [],
        }
    )
    make = speech_hearing(heard("Yes, that is correct."))

    result = await run_speech(broken, Settings(), root=ROOT, make_speech=make)

    [failure] = result.failures
    assert failure.case == "not_audio"
    assert failure.detail.startswith("crashed: InvalidAudioError:")
    assert result.metric("wer").value == 0.0  # the readable clip was still heard


async def test_order_prefix_repair_is_measured_separately_from_raw_recognition():
    transcript = heard("Meu pedido é MG482913").model_copy(update={"language": "pt"})
    clip = DATASET.clips[0].model_copy(update={"language": "pt"})
    dataset = DATASET.model_copy(update={"clips": [clip], "round_trip": []})
    result = await run_speech(
        dataset, Settings(), root=ROOT, make_speech=speech_hearing(transcript)
    )
    assert result.metric("order_exact_rate").detail == "0/1"
    assert result.metric("order_after_repair_rate").detail == "1/1"
