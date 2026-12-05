"""Real local speech (ADR-C): faster-whisper STT and Kokoro TTS through the factory's adapters.

Weights download into INTAKE_SPEECH_CACHE_DIR on the first run (~0.6 GB). Each test skips with a
labelled reason when a model can't be loaded (no weights and no network, broken install). Asserts
on recognised words, language and audio shape, never on exact punctuation.
"""

import asyncio
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from intake_agent.channels.spoken import speakable
from intake_agent.clock import SpeakableTicketIds
from intake_agent.config import Settings
from intake_agent.domain.fields import check_order_number_heard
from intake_agent.factory import make_speech
from intake_agent.speech import (
    Audio,
    SpeechModelUnavailableError,
    SpeechToText,
    TextToSpeech,
)
from intake_agent.speech.audio import is_silent, read_wav, write_wav
from intake_agent.speech.kokoro_adapter import KOKORO_SAMPLE_RATE, KokoroTextToSpeech
from intake_agent.speech.whisper_adapter import FasterWhisperSpeechToText

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent.parent / "fixtures" / "speech"
SPEECH = make_speech(Settings(use_fakes=False))  # loads nothing until a test uses it


def comparable(text: str) -> str:
    """Lowercase words only: punctuation and spacing differ between runs and model sizes."""
    return " ".join(re.findall(r"\w+", text.lower()))


@pytest.fixture(scope="module")
def stt() -> SpeechToText:
    """The real recogniser, loaded once (downloading the weights on the first run)."""
    stt = SPEECH.stt
    assert isinstance(stt, FasterWhisperSpeechToText)
    try:
        asyncio.run(stt.check_ready())
    except SpeechModelUnavailableError as exc:
        pytest.skip(f"local model runtime unavailable — Whisper: {exc}")
    return stt


async def test_whisper_hears_the_english_fixture_clip_with_its_language(stt):
    transcript = await stt.transcribe(read_wav(FIXTURES / "damaged_tent_en.wav"))

    assert comparable(transcript.text) == "hi the tent i ordered arrived with a broken pole"
    assert transcript.language == "en"
    assert not transcript.low_confidence
    assert transcript.duration_s == pytest.approx(3.1, abs=0.1)


async def test_whisper_detects_spanish_in_the_spanish_fixture_clip(stt):
    transcript = await stt.transcribe(read_wav(FIXTURES / "late_order_es.wav"))

    assert comparable(transcript.text) == "hola mi pedido llegó tarde y la caja estaba rota"
    assert transcript.language == "es"
    assert not transcript.low_confidence


async def test_room_noise_without_speech_is_an_empty_transcript(stt):
    hiss = np.random.default_rng(7).normal(0, 0.01, 32_000)  # 2 s, well above digital silence
    noise = Audio(pcm=(hiss * 32767).astype("<i2").tobytes(), sample_rate=16_000)

    transcript = await stt.transcribe(noise)

    assert transcript.is_empty  # Whisper's voice-activity filter found no speech


def test_an_unknown_whisper_model_is_unavailable_with_the_fix(tmp_path):
    stt = make_speech(
        Settings(use_fakes=False, stt_model="enormous", speech_cache_dir=tmp_path)
    ).stt
    assert isinstance(stt, FasterWhisperSpeechToText)

    with pytest.raises(SpeechModelUnavailableError, match="Fix: set INTAKE_STT_MODEL"):
        asyncio.run(stt.check_ready())


def test_whisper_weights_missing_offline_is_unavailable_with_the_download_fix(tmp_path):
    """No weights in the cache and no network (Hugging Face offline mode, read at import)."""
    script = (
        "import asyncio\n"
        "from intake_agent.config import Settings\n"
        "from intake_agent.factory import make_speech\n"
        "from intake_agent.speech import SpeechModelUnavailableError\n"
        f"stt = make_speech(Settings(use_fakes=False, stt_model='tiny', "
        f"speech_cache_dir={str(tmp_path)!r})).stt\n"
        "try:\n"
        "    asyncio.run(stt.check_ready())\n"
        "except SpeechModelUnavailableError as exc:\n"
        "    print(exc)\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "HF_HUB_OFFLINE": "1"},
    )

    assert "Whisper model tiny is not in" in result.stdout
    assert "Fix: connect to the internet and start again" in result.stdout
    assert "Traceback" not in result.stderr


@pytest.fixture(scope="module")
def tts() -> TextToSpeech:
    """The real voice, loaded once (downloading the model and voices on the first run)."""
    tts = SPEECH.tts
    assert isinstance(tts, KokoroTextToSpeech)
    try:
        asyncio.run(tts.check_ready())
    except SpeechModelUnavailableError as exc:
        pytest.skip(f"local model runtime unavailable — Kokoro: {exc}")
    return tts


REPLY = "Thanks! Could you tell me what went wrong with the tent, and how urgent it is?"


async def test_kokoro_speaks_a_reply_as_audio_at_its_sample_rate(tts, tmp_path):
    audio = await tts.synthesize(REPLY)

    write_wav(tmp_path / "reply.wav", audio)  # listen-check: afplay <path>
    saved = read_wav(tmp_path / "reply.wav")
    assert saved.sample_rate == KOKORO_SAMPLE_RATE
    assert 2.0 < saved.duration_s < 15.0  # a short sentence, not silence or a runaway
    assert not is_silent(saved)


async def test_kokoro_speaks_a_spanish_reply_with_the_spanish_voice(tts):
    audio = await tts.synthesize("Gracias. ¿Cuál es su número de pedido?", language="es")

    assert audio.sample_rate == KOKORO_SAMPLE_RATE
    assert audio.duration_s > 1.0
    assert not is_silent(audio)


async def test_an_order_number_survives_the_round_trip_from_voice_to_text(tts, stt):
    audio = await tts.synthesize("My order number is N G 4 8 2 9 1 3.")

    transcript = await stt.transcribe(audio)

    print(f"round trip heard: {transcript.text!r} ({transcript.confidence:.2f})")
    assert transcript.language == "en"
    check_order_number_heard("NG-482913", transcript.text)  # the digits are recognisable


async def test_a_read_back_order_number_spoken_spelled_out_is_heard_as_one_order_number(tts, stt):
    audio = await tts.synthesize(speakable("Let me read your ticket back. Order NG-482913."))

    transcript = await stt.transcribe(audio)

    print(f"read-back heard: {transcript.text!r} ({transcript.confidence:.2f})")
    check_order_number_heard("NG-482913", transcript.text)


ROUND_TRIP_IDS = 20


async def test_spoken_ticket_ids_can_be_written_down_exactly_at_least_19_times_in_20(tts, stt):
    """Random ids from the speakable alphabet, spelled out by Kokoro and heard by Whisper."""
    ids = SpeakableTicketIds(random.Random(2026))
    exact = []
    for ticket_id in (ids.new_id() for _ in range(ROUND_TRIP_IDS)):
        audio = await tts.synthesize(speakable(f"Your ticket number is {ticket_id}."))
        heard = (await stt.transcribe(audio)).text
        written = re.sub(r"\W", "", heard.lower())
        exact.append(ticket_id.replace("-", "").lower() in written)
        print(f"{ticket_id} heard as {heard!r}")

    print(f"ticket ids exact: {sum(exact)}/{ROUND_TRIP_IDS}")
    assert sum(exact) >= ROUND_TRIP_IDS - 1


def test_corrupt_kokoro_weights_are_unavailable_with_the_fix(tmp_path):
    kokoro_dir = tmp_path / "kokoro"
    kokoro_dir.mkdir()
    for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
        (kokoro_dir / name).write_bytes(b"half a download")
    tts = make_speech(Settings(use_fakes=False, speech_cache_dir=tmp_path)).tts
    assert isinstance(tts, KokoroTextToSpeech)

    with pytest.raises(SpeechModelUnavailableError, match=f"Fix: delete {kokoro_dir}"):
        asyncio.run(tts.check_ready())
