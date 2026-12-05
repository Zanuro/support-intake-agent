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
