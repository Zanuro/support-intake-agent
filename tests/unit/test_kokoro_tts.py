"""Kokoro TTS adapter against a stand-in for the vendor model (no weights, no kokoro_onnx).

The adapter gets a loader returning an object shaped like `kokoro_onnx.Kokoro`; the real model runs
in the integration lane (`tests/integration/test_speech.py`).
"""

import struct
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np
import pytest

from intake_agent.speech import (
    SpeechErrorKind,
    SpeechModelUnavailableError,
    SynthesisFailedError,
)
from intake_agent.speech.kokoro_adapter import KokoroTextToSpeech, fetch_weights

KOKORO_RATE = 24_000
VOICES = {"es": "ef_dora", "pt": "pf_dora"}


class StandInKokoro:
    """Answers `create` like kokoro-onnx: float32 samples in [-1, 1] and the sample rate."""

    def __init__(
        self, samples: list[float] | None = None, fails_with: Exception | None = None
    ) -> None:
        self.samples = samples if samples is not None else [0.0, 0.5, -0.5, 1.5]
        self.fails_with = fails_with
        self.calls: list[dict[str, object]] = []

    def create(self, text: str, voice: str, speed: float = 1.0, lang: str = "en-us"):
        self.calls.append({"text": text, "voice": voice, "lang": lang})
        if self.fails_with is not None:
            raise self.fails_with
        return np.array(self.samples, dtype=np.float32), KOKORO_RATE

    def get_voices(self) -> list[str]:
        return ["af_heart", "ef_dora", "pf_dora"]


def adapter(
    model: StandInKokoro, load: Callable[[], StandInKokoro] | None = None
) -> KokoroTextToSpeech:
    return KokoroTextToSpeech(
        load or (lambda: model),
        model_file="kokoro-v1.0.int8.onnx",
        cache_dir=Path("/cache/kokoro"),
        default_voice="af_heart",
        voices_by_language=VOICES,
    )


async def test_a_reply_becomes_16_bit_audio_at_the_model_sample_rate():
    model = StandInKokoro([0.0, 0.5, -0.5, 1.5])  # 1.5: out of range, clipped

    audio = await adapter(model).synthesize("Thanks, what is your order number?")

    assert audio.sample_rate == KOKORO_RATE
    assert struct.unpack("<4h", audio.pcm) == (0, 16383, -16383, 32767)
    assert model.calls == [
        {"text": "Thanks, what is your order number?", "voice": "af_heart", "lang": "en-us"}
    ]


async def test_a_spanish_reply_is_spoken_by_the_spanish_voice_with_spanish_phonemes():
    model = StandInKokoro()

    await adapter(model).synthesize("Hola, ¿cuál es su número de pedido?", language="es")

    assert model.calls[0]["voice"] == "ef_dora"
    assert model.calls[0]["lang"] == "es"


@pytest.mark.parametrize("text", ["", "   \n"])
async def test_a_blank_reply_is_empty_audio_without_running_the_model(text):
    model = StandInKokoro()

    audio = await adapter(model).synthesize(text)

    assert audio.pcm == b""
    assert audio.sample_rate == KOKORO_RATE
    assert model.calls == []


@pytest.mark.parametrize(
    "vendor_error",
    [
        ValueError("Nothing to synthesize, '…' produced no phonemes"),
        RuntimeError('language "es" is not supported by the espeak backend'),
    ],
)
async def test_a_failure_inside_the_model_is_a_synthesis_failure(vendor_error):
    model = StandInKokoro(fails_with=vendor_error)

    with pytest.raises(SynthesisFailedError, match="kokoro") as caught:
        await adapter(model).synthesize("…")
    assert caught.value.kind is SpeechErrorKind.SYNTHESIS_FAILED
    assert caught.value.__cause__ is vendor_error


def failing_loader(error: Exception):
    def load() -> StandInKokoro:
        raise error

    return load


@pytest.mark.parametrize(
    ("load_error", "fix"),
    [
        (FileNotFoundError("Model file not found"), "delete /cache/kokoro"),
        (RuntimeError("ONNX Runtime: INVALID_PROTOBUF"), "delete /cache/kokoro"),
        (ImportError("No module named 'kokoro_onnx'"), "uv sync"),
    ],
    ids=["weights missing", "corrupt weights", "no lib"],
)
async def test_a_model_that_cannot_be_loaded_is_unavailable_with_the_fix(load_error, fix):
    tts = adapter(StandInKokoro(), load=failing_loader(load_error))

    with pytest.raises(SpeechModelUnavailableError, match="Fix:") as caught:
        await tts.check_ready()
    assert caught.value.kind is SpeechErrorKind.MODEL_UNAVAILABLE
    assert "kokoro-v1.0.int8.onnx" in str(caught.value)
    assert fix in str(caught.value)


async def test_a_configured_voice_the_model_does_not_have_is_unavailable_naming_the_voices():
    tts = KokoroTextToSpeech(
        StandInKokoro,
        model_file="kokoro-v1.0.int8.onnx",
        cache_dir=Path("/cache/kokoro"),
        default_voice="af_heart",
        voices_by_language={"es": "ef_nobody"},
    )

    with pytest.raises(SpeechModelUnavailableError, match="ef_nobody") as caught:
        await tts.check_ready()
    assert "Fix: " in str(caught.value)
    assert "ef_dora" in str(caught.value)  # what the voices file does have


RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"


class StandInReleases:
    """Serves the release files over an in-process httpx transport and records the requests."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requested: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requested.append(str(request.url))
        return httpx.Response(self.status, content=f"bytes of {request.url.path}".encode())

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))


def test_missing_weights_are_downloaded_into_the_cache_dir(tmp_path):
    releases = StandInReleases()

    with releases.client() as client:
        model, voices = fetch_weights("kokoro-v1.0.int8.onnx", tmp_path / "kokoro", client)

    assert releases.requested == [
        f"{RELEASE}/kokoro-v1.0.int8.onnx",
        f"{RELEASE}/voices-v1.0.bin",
    ]
    assert model == tmp_path / "kokoro" / "kokoro-v1.0.int8.onnx"
    assert model.read_bytes().endswith(b"kokoro-v1.0.int8.onnx")
    assert voices.read_bytes().endswith(b"voices-v1.0.bin")


def test_weights_already_in_the_cache_dir_are_not_downloaded_again(tmp_path):
    for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
        (tmp_path / name).write_bytes(b"cached")
    releases = StandInReleases()

    with releases.client() as client:
        model, _ = fetch_weights("kokoro-v1.0.int8.onnx", tmp_path, client)

    assert releases.requested == []
    assert model.read_bytes() == b"cached"


class DroppedConnection(StandInReleases):
    """Sends the first bytes of the file, then the connection drops."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requested.append(str(request.url))

        def body():
            yield b"partial"
            raise httpx.ReadError("connection reset", request=request)

        return httpx.Response(200, content=body())


@pytest.mark.parametrize(
    "releases",
    [StandInReleases(status=404), DroppedConnection()],
    ids=["not found", "connection dropped mid-file"],
)
def test_a_failed_download_is_unavailable_with_the_manual_fix_and_leaves_no_file(
    tmp_path, releases
):
    with releases.client() as client, pytest.raises(SpeechModelUnavailableError) as caught:
        fetch_weights("kokoro-v1.0.int8.onnx", tmp_path, client)

    message = str(caught.value)
    assert f"{RELEASE}/kokoro-v1.0.int8.onnx" in message
    assert f"Fix: check the internet connection and start again, or download it by hand: " \
        f"curl -L -o {tmp_path / 'kokoro-v1.0.int8.onnx'}" in message  # fmt: skip
    assert caught.value.kind is SpeechErrorKind.MODEL_UNAVAILABLE
    assert list(tmp_path.iterdir()) == []  # a half file would look like a corrupt model later
