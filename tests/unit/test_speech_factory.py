"""Speech wiring: settings pick Fake or real adapters; nothing heavy loads until speech is used."""

import subprocess
import sys

import pytest
from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.factory import make_speech, whisper_device
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

HEAVY_MODULES = {"faster_whisper", "ctranslate2", "kokoro_onnx", "onnxruntime", "av"}


def test_fakes_setting_gives_fake_speech():
    speech = make_speech(Settings(use_fakes=True))

    assert isinstance(speech.stt, FakeSpeechToText)
    assert isinstance(speech.tts, FakeTextToSpeech)


def test_real_speech_uses_the_configured_model_voice_and_cache_dir(tmp_path):
    settings = Settings(
        use_fakes=False,
        stt_model="base",
        tts_model="kokoro-v1.0.onnx",
        tts_voice="bf_emma",
        speech_cache_dir=tmp_path,
    )

    speech = make_speech(settings)

    assert speech.stt.model_id == "faster-whisper:base"
    assert speech.tts.model_id == "kokoro:kokoro-v1.0.onnx"
    assert list(tmp_path.iterdir()) == []  # nothing loaded or downloaded until first use


def test_building_real_speech_does_not_import_the_heavy_vendor_libraries(tmp_path):
    """The unit lane and the text chat must not pay for CTranslate2 / ONNX Runtime."""
    script = (
        "import sys\n"
        "from intake_agent.config import Settings\n"
        "from intake_agent.factory import make_speech\n"
        f"make_speech(Settings(use_fakes=False, speech_cache_dir={str(tmp_path)!r}))\n"
        f"print(sorted(m for m in {sorted(HEAVY_MODULES)!r} if m in sys.modules))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=60
    )

    assert result.stdout.strip() == "[]"


def test_speech_settings_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("INTAKE_STT_MODEL", "tiny")
    monkeypatch.setenv("INTAKE_TTS_VOICE", "am_adam")
    monkeypatch.setenv("INTAKE_TTS_VOICES", "es=em_alex, pt=pm_alex")
    monkeypatch.setenv("INTAKE_SPEECH_CACHE_DIR", str(tmp_path))

    settings = Settings(_env_file=None)

    assert (settings.stt_model, settings.tts_voice) == ("tiny", "am_adam")
    assert settings.tts_voices == {"es": "em_alex", "pt": "pm_alex"}
    assert settings.speech_cache_dir == tmp_path


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("INTAKE_STT_MIN_CONFIDENCE", "1.5"),
        ("INTAKE_TTS_MODEL", "kokoro-v9.onnx"),
        ("INTAKE_TTS_VOICES", "ef_dora"),  # no language
    ],
)
def test_an_invalid_speech_setting_is_refused_naming_it(monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError, match=name.removeprefix("INTAKE_").lower()):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("setting", "system", "machine", "device"),
    [
        ("auto", "Darwin", "arm64", "mps"),  # Apple Silicon: the GPU, cpu if it fails
        ("auto", "Linux", "x86_64", "cpu"),  # Docker, CI
        ("auto", "Darwin", "x86_64", "cpu"),  # Intel Mac: no Metal backend in CTranslate2
        ("cpu", "Darwin", "arm64", "cpu"),
        ("mps", "Linux", "aarch64", "mps"),  # asked for explicitly: tried, cpu if it fails
    ],
)
def test_the_whisper_device_is_the_apple_gpu_when_auto_on_apple_silicon(
    setting, system, machine, device
):
    assert whisper_device(setting, system=system, machine=machine) == device


def test_whisper_picks_its_device_itself_by_default():
    assert Settings(_env_file=None).stt_device == "auto"
