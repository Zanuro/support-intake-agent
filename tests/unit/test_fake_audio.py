"""The audio Fake used by the channel tests: playback can take time and be stopped (barge-in)."""

import asyncio

from intake_agent.audio.fake import FakeAudio
from intake_agent.speech import Audio

REPLY = Audio(pcm=b"\x01\x00" * 2400, sample_rate=24_000)


async def test_playback_is_instant_and_complete_by_default():
    audio = FakeAudio()

    assert await asyncio.wait_for(audio.play(REPLY), timeout=5) is True
    assert audio.played == [REPLY]


async def test_a_slow_playback_ends_early_when_stopped():
    audio = FakeAudio(play_s=5)
    stop = asyncio.Event()

    playing = asyncio.create_task(audio.play(REPLY, stop))
    await asyncio.sleep(0.01)
    stop.set()

    assert await asyncio.wait_for(playing, timeout=1) is False
    assert audio.played == [REPLY] and audio.stopped == 1


SPOKEN = Audio(pcm=b"\x10\x00" * 16_000, sample_rate=16_000)  # 1 s


async def test_a_recording_is_handed_over_block_by_block_until_the_listener_stops_it():
    audio = FakeAudio([SPOKEN])
    stop = asyncio.Event()
    blocks = []

    def listen(block):
        blocks.append(block)
        if len(blocks) == 3:  # the end-of-speech detector decides
            stop.set()

    recorded = await asyncio.wait_for(audio.record(stop, listen), timeout=5)

    assert len(blocks) == 3 and all(blocks)
    assert recorded == SPOKEN
