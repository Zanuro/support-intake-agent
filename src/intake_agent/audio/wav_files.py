"""File-driven AudioIO: WAV files stand in for the customer's voice.

Each `record` call returns the next `*.wav` file of the input directory, in name order, without
waiting for Enter; after the last one the customer has nothing more to say. Lets the real voice
path (STT → agent → TTS) run without a microphone: demos, scenario runs, automated checks.
"""

import asyncio
from pathlib import Path

from intake_agent.audio.port import (
    AudioDeviceUnavailableError,
    AudioIO,
    BlockListener,
    PlaybackFailedError,
    RecordingFailedError,
)
from intake_agent.speech import Audio, InvalidAudioError
from intake_agent.speech.audio import read_wav, write_wav


class WavFileAudio:
    def __init__(
        self, input_dir: Path, *, speaker: AudioIO | None = None, output_dir: Path | None = None
    ) -> None:
        """Replies are played on `speaker`, or written to `output_dir` as reply-001.wav, … ."""
        self._input_dir = input_dir
        self._speaker = speaker
        self._output_dir = output_dir
        self._replies = 0
        self._pending: list[Path] | None = None

    async def check_ready(self) -> None:
        """Startup check: the input folder holds at least one WAV file."""
        if not await asyncio.to_thread(_utterance_files, self._input_dir):
            raise AudioDeviceUnavailableError(
                f"No .wav files in {self._input_dir} (INTAKE_VOICE_INPUT_DIR). Fix: put the "
                "customer's utterances there as 16-bit mono WAV files, or unset it to talk into "
                "the microphone."
            )
        if self._speaker is not None:
            await self._speaker.check_ready()

    async def record(
        self, stop: asyncio.Event, on_block: BlockListener | None = None
    ) -> Audio | None:
        """The next utterance file, or None when all have been said (whole files: no blocks
        for a listener, the file is the utterance)."""
        if self._pending is None:
            self._pending = await asyncio.to_thread(_utterance_files, self._input_dir)
        if not self._pending:
            return None
        try:
            return await asyncio.to_thread(read_wav, self._pending.pop(0))
        except InvalidAudioError as exc:  # names the file and the expected format
            raise RecordingFailedError(str(exc)) from exc

    async def play(self, audio: Audio, stop: asyncio.Event | None = None) -> bool:
        finished = True
        if self._speaker is not None:
            finished = await self._speaker.play(audio, stop)
        if self._output_dir is not None:
            self._replies += 1
            path = self._output_dir / f"reply-{self._replies:03d}.wav"
            try:
                await asyncio.to_thread(_save, path, audio)
            except OSError as exc:
                raise PlaybackFailedError(f"Cannot write the reply to {path}: {exc}") from exc
        return finished


def _utterance_files(folder: Path) -> list[Path]:
    """`*.wav` in name order; none for a missing or unreadable folder."""
    try:
        return sorted(folder.glob("*.wav"))
    except OSError:
        return []


def _save(path: Path, audio: Audio) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_wav(path, audio)
