"""Real hosted speech-to-text (PRD 002 ADR-J): Groq Whisper on the OpenAI-compatible
`/audio/transcriptions` endpoint (or whatever INTAKE_LLM_BASE_URL points at).

Skips with a labelled reason when INTAKE_LLM_API_KEY is not set, or when macOS `say` (the voice
that speaks the clip) is not available, e.g. in the Docker lane.
"""

import shutil
import subprocess

import httpx
import pytest

from intake_agent.config import Settings
from intake_agent.llm.openai_compatible import provider_label
from intake_agent.speech import RecordedAudio
from intake_agent.speech.audio import read_wav
from intake_agent.speech.hosted_stt import OpenAICompatibleSpeechToText

pytestmark = pytest.mark.integration

SETTINGS = Settings()


@pytest.fixture
async def hosted_stt():
    if SETTINGS.llm_api_key is None:
        pytest.skip("hosted speech key unavailable — INTAKE_LLM_API_KEY not set")
    async with httpx.AsyncClient(
        base_url=SETTINGS.llm_base_url, timeout=SETTINGS.stt_timeout_s
    ) as client:
        stt = OpenAICompatibleSpeechToText(
            client,
            SETTINGS.stt_hosted_model,
            api_key=SETTINGS.llm_api_key,
            min_confidence=SETTINGS.stt_min_confidence,
            provider=provider_label(SETTINGS.llm_base_url),
        )
        await stt.check_ready()
        yield stt


@pytest.fixture
def spoken_order_number(tmp_path):
    """A short clip of its own: ids inside long sentences are misheard more often (TASK-011)."""
    if shutil.which("say") is None:
        pytest.skip("macOS `say` unavailable — no voice to speak the clip")
    clip = tmp_path / "order.wav"
    subprocess.run(
        ["say", "-o", str(clip), "--file-format=WAVE", "--data-format=LEI16@16000",
         "My order number is N G 4 8 2 9 1 3."],
        check=True,
        timeout=30,
    )  # fmt: skip
    return clip


async def test_a_spoken_order_number_is_transcribed_with_language_and_confidence(
    hosted_stt, spoken_order_number
):
    recording = RecordedAudio(
        data=spoken_order_number.read_bytes(), content_type="audio/wav", filename="order.wav"
    )

    transcript = await hosted_stt.transcribe_file(recording)

    assert "482913" in transcript.text.replace(" ", "").replace("-", "")
    assert transcript.language == "en"
    assert 0.5 < transcript.confidence <= 1.0 and not transcript.low_confidence


async def test_pcm_audio_through_the_speech_port_gives_the_same_words(
    hosted_stt, spoken_order_number
):
    transcript = await hosted_stt.transcribe(read_wav(spoken_order_number))

    assert "482913" in transcript.text.replace(" ", "").replace("-", "")
