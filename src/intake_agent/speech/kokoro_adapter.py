"""TextToSpeech on Kokoro (ADR-C): the 82M-parameter Kokoro model on ONNX Runtime (kokoro-onnx).

The vendor model is built by an injected loader, on first use, inside a worker thread; the module
imports `kokoro_onnx` only inside `load_kokoro_model`, so importing this file stays light.
"""

import asyncio
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
from numpy.typing import NDArray

from intake_agent.speech.port import Audio, SpeechModelUnavailableError, SynthesisFailedError
from intake_agent.speech.voices import phoneme_language, voice_for

PCM_MAX = 32767
RELEASE_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
VOICES_FILE = "voices-v1.0.bin"
DOWNLOAD_TIMEOUT_S = 60.0  # per network read, not for the whole file
KOKORO_SAMPLE_RATE = 24_000  # what Kokoro v1.0 produces


class KokoroEngine(Protocol):
    """The part of `kokoro_onnx.Kokoro` this adapter uses."""

    def create(
        self, text: str, voice: str, speed: float = 1.0, lang: str = "en-us"
    ) -> tuple[NDArray[np.float32], int]: ...

    def get_voices(self) -> list[str]: ...


class KokoroTextToSpeech:
    def __init__(
        self,
        load: Callable[[], KokoroEngine],
        *,
        model_file: str,
        cache_dir: Path,
        default_voice: str,
        voices_by_language: Mapping[str, str],
    ) -> None:
        self._load = load
        self._model_file = model_file
        self._cache_dir = cache_dir
        self._default_voice = default_voice
        self._voices = dict(voices_by_language)
        self._engine: KokoroEngine | None = None
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return f"kokoro:{self._model_file}"

    async def synthesize(self, text: str, language: str | None = None) -> Audio:
        if not text.strip():  # nothing to say (Kokoro raises on text without phonemes)
            return Audio(pcm=b"", sample_rate=KOKORO_SAMPLE_RATE)
        voice = voice_for(language, default=self._default_voice, by_language=self._voices)
        return await asyncio.to_thread(self._synthesize, text, voice)

    def _synthesize(self, text: str, voice: str) -> Audio:
        engine = self._loaded()
        try:
            samples, sample_rate = engine.create(text, voice=voice, lang=phoneme_language(voice))
        except (ValueError, RuntimeError) as exc:
            raise SynthesisFailedError(f"Speech synthesis ({self.model_id}) failed: {exc}") from exc
        return Audio(pcm=_pcm16(samples), sample_rate=sample_rate)

    async def check_ready(self) -> None:
        """Startup check: load the model now (downloading it on first use), not mid-conversation,
        and make sure every configured voice exists."""
        engine = await asyncio.to_thread(self._loaded)
        available = engine.get_voices()
        for voice in (self._default_voice, *self._voices.values()):
            phoneme_language(voice)
            if voice not in available:
                raise SpeechModelUnavailableError(
                    f"Voice {voice} is not in the Kokoro voices file. Fix: set INTAKE_TTS_VOICE / "
                    f"INTAKE_TTS_VOICES to one of: {', '.join(available)}."
                )

    def _loaded(self) -> KokoroEngine:
        with self._lock:
            if self._engine is None:
                self._engine = self._load_translated()
            return self._engine

    def _load_translated(self) -> KokoroEngine:
        try:
            return self._load()
        except ImportError as exc:  # broken install, missing native library
            raise SpeechModelUnavailableError(
                f"kokoro-onnx (for model {self._model_file}) could not be imported ({exc}). "
                "Fix: run `uv sync`."
            ) from exc
        except (OSError, RuntimeError) as exc:  # missing/corrupt files, espeak-ng not loadable
            raise SpeechModelUnavailableError(
                f"Kokoro model {self._model_file} in {self._cache_dir} could not be loaded "
                f"({exc}). Fix: delete {self._cache_dir} and start again to download it afresh."
            ) from exc


def _pcm16(samples: NDArray[np.float32]) -> bytes:
    """float samples in [-1, 1] (clipped) → 16-bit little-endian PCM."""
    return (np.clip(samples, -1.0, 1.0) * PCM_MAX).astype("<i2").tobytes()


def load_kokoro_model(model_file: str, cache_dir: Path) -> KokoroEngine:
    """The real Kokoro model, its files downloaded into `cache_dir` on first use. Imports
    kokoro_onnx (ONNX Runtime) here, not at module import; ONNX Runtime's own exception types
    (not OSError/RuntimeError) become RuntimeError so the adapter labels them."""
    with httpx.Client(timeout=DOWNLOAD_TIMEOUT_S) as client:
        model_path, voices_path = fetch_weights(model_file, cache_dir, client)
    from kokoro_onnx import Kokoro
    from onnxruntime.capi.onnxruntime_pybind11_state import (  # ty: ignore[import-not-found]
        Fail,  # (compiled module without type stubs)
        InvalidProtobuf,
        NoSuchFile,
    )

    try:
        return Kokoro(str(model_path), str(voices_path))
    except (Fail, InvalidProtobuf, NoSuchFile) as exc:
        raise RuntimeError(f"ONNX Runtime could not load {model_path}: {exc}") from exc


def fetch_weights(model_file: str, cache_dir: Path, client: httpx.Client) -> tuple[Path, Path]:
    """The model and voices files in `cache_dir`, downloaded from the kokoro-onnx release first
    if missing. Returns (model path, voices path)."""
    paths = []
    for name in (model_file, VOICES_FILE):
        path = cache_dir / name
        if not path.exists():
            _download(client, f"{RELEASE_URL}/{name}", path)
        paths.append(path)
    return paths[0], paths[1]


def _download(client: httpx.Client, url: str, path: Path) -> None:
    """Download to a temporary name and rename when complete: a half file never looks like a
    (corrupt) model on the next start."""
    partial = path.with_name(path.name + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with client.stream("GET", url, follow_redirects=True) as response:
            response.raise_for_status()
            with partial.open("wb") as out:
                for chunk in response.iter_bytes():
                    out.write(chunk)
        partial.replace(path)
    except (httpx.HTTPError, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise SpeechModelUnavailableError(
            f"Kokoro file {path.name} is not in {path.parent} and could not be downloaded from "
            f"{url} ({exc}). Fix: check the internet connection and start again, or download it "
            f"by hand: curl -L -o {path} {url}"
        ) from exc
