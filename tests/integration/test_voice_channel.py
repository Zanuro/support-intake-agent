"""The voice channel with the real speech models and file-driven audio (no microphone): a fixture
clip is heard with its recognition details, and the reply is spoken into a WAV file."""

import asyncio
import io
import shutil
from pathlib import Path

import pytest

from intake_agent.audio.wav_files import WavFileAudio
from intake_agent.channels import Utterance
from intake_agent.channels.voice import VoiceChannel, VoiceOptions, press_enter
from intake_agent.config import Settings
from intake_agent.factory import make_speech
from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.audio import is_silent, read_wav

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent.parent / "fixtures" / "speech"


async def test_a_spoken_fixture_is_heard_and_the_reply_is_spoken_back(tmp_path):
    said, replies = tmp_path / "said", tmp_path / "replies"
    said.mkdir()
    shutil.copy(FIXTURES / "damaged_tent_en.wav", said / "01.wav")
    speech = make_speech(Settings(use_fakes=False))
    try:
        await speech.stt.check_ready()
        await speech.tts.check_ready()
    except SpeechModelUnavailableError as exc:
        pytest.skip(f"local model runtime unavailable — speech: {exc}")
    output = io.StringIO()
    channel = VoiceChannel(
        stt=speech.stt,
        tts=speech.tts,
        audio=WavFileAudio(said, output_dir=replies),
        read_line=press_enter,
        output=output,
        options=VoiceOptions(),
    )

    heard = await asyncio.wait_for(channel.receive(), timeout=60)
    await asyncio.wait_for(channel.send("Sorry to hear that. What is your order number?"), 60)

    assert isinstance(heard, Utterance)
    assert "broken pole" in heard.text.lower()
    assert heard.stt is not None and heard.stt.language == "en"
    assert heard.stt.audio_ms == pytest.approx(3100, abs=100) and heard.stt.confidence > 0.4
    assert channel.take_problems() == []
    reply = read_wav(replies / "reply-001.wav")
    assert reply.duration_s > 1.0 and not is_silent(reply)
