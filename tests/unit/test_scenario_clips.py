"""Voice scenarios speak the customer's lines into WAV clips with macOS `say` at test time.
Without `say` (Linux, Docker) that is a labelled reason to skip, never a crash."""

import pytest

from intake_agent.scenarios.clips import ClipGenerationError, ClipToolUnavailableError, say_clips


async def test_without_the_say_tool_clips_are_unavailable_with_a_labelled_reason(tmp_path):
    with pytest.raises(ClipToolUnavailableError, match="need macOS `say`"):
        await say_clips(["Hello."], tmp_path, say_command="no-such-say-tool")

    assert list(tmp_path.iterdir()) == []


async def test_a_say_tool_that_fails_is_a_clip_error_naming_the_line(tmp_path):
    with pytest.raises(ClipGenerationError, match="could not speak line 1"):
        await say_clips(["Hello."], tmp_path, say_command="false")  # exits 1, writes nothing


async def test_clips_are_spoken_in_the_voice_asked_for(tmp_path):
    """The demo's Spanish customer speaks with a Spanish voice (Paulina), not the default."""
    calls = tmp_path / "calls.txt"
    fake_say = tmp_path / "fake-say"
    fake_say.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n', encoding="utf-8")
    fake_say.chmod(0o755)
    folder = tmp_path / "clips"
    folder.mkdir()

    clips = await say_clips(["Hola.", "Sí."], folder, say_command=str(fake_say), voice="Paulina")

    assert [c.name for c in clips] == ["01.wav", "02.wav"]
    assert calls.read_text(encoding="utf-8").count("-v Paulina") == 2
