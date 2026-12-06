"""Audio Fake: scripted recordings and a speaker that only remembers what it played."""

import asyncio
from collections.abc import Sequence

from intake_agent.audio.port import AudioDeviceUnavailableError, AudioError
from intake_agent.speech import Audio


class FakeAudio:
    """`record` waits until told to stop, then returns the next scripted recording (or raises the
    scripted `AudioError`); None once the script is used up. `play` remembers the audio, or
    raises the next of `play_failures`; each playback lasts `play_s` unless stopped first."""

    def __init__(
        self,
        recordings: Sequence[Audio | AudioError] = (),
        *,
        play_failures: Sequence[AudioError] = (),
        unavailable: AudioDeviceUnavailableError | None = None,
        play_s: float = 0.0,
    ) -> None:
        self._recordings = list(recordings)
        self._play_failures = list(play_failures)
        self._unavailable = unavailable
        self._play_s = play_s
        self.played: list[Audio] = []
        self.stopped = 0  # playbacks cut short by `stop`

    async def check_ready(self) -> None:
        if self._unavailable is not None:
            raise self._unavailable

    async def record(self, stop: asyncio.Event) -> Audio | None:
        await stop.wait()
        if not self._recordings:
            return None
        recording = self._recordings.pop(0)
        if isinstance(recording, AudioError):
            raise recording
        return recording

    async def play(self, audio: Audio, stop: asyncio.Event | None = None) -> bool:
        if self._play_failures:
            raise self._play_failures.pop(0)
        self.played.append(audio)
        if stop is None:
            await asyncio.sleep(self._play_s)
            return True
        try:
            await asyncio.wait_for(stop.wait(), timeout=self._play_s)
        except TimeoutError:
            return True
        self.stopped += 1
        return False
