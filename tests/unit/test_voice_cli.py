"""The real voice entry point (`make voice` runs `python -m intake_agent --voice`), offline: Fake
speech models and WAV files instead of a microphone, so no device is needed."""

import json
import os
import subprocess
import sys

from intake_agent.speech import Audio
from intake_agent.speech.audio import write_wav


def run_voice(tmp_path, **env):
    return subprocess.run(
        [sys.executable, "-m", "intake_agent", "--voice"],
        input="",
        capture_output=True,
        text=True,
        cwd=tmp_path,  # no .env here: only the variables below apply
        env={**os.environ, "INTAKE_DATA_DIR": str(tmp_path / "out"), **env},
        timeout=30,
    )


def test_without_a_way_to_hear_the_customer_voice_does_not_start_and_points_to_make_chat(
    tmp_path,
):
    empty = tmp_path / "no-utterances"
    empty.mkdir()

    result = run_voice(tmp_path, INTAKE_USE_FAKES="true", INTAKE_VOICE_INPUT_DIR=str(empty))

    assert result.returncode == 2
    assert "Cannot start:" in result.stderr
    assert "make chat" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "out").exists()


def test_a_file_driven_voice_run_is_stored_as_a_voice_conversation(tmp_path):
    utterances, replies = tmp_path / "said", tmp_path / "replies"
    utterances.mkdir()
    write_wav(utterances / "01.wav", Audio(pcm=b"\x10\x00" * 16_000, sample_rate=16_000))

    result = run_voice(
        tmp_path,
        INTAKE_USE_FAKES="true",  # the Fake recogniser hears nothing in it
        INTAKE_VOICE_INPUT_DIR=str(utterances),
        INTAKE_VOICE_OUTPUT_DIR=str(replies),
    )

    assert result.returncode == 0, result.stderr
    assert "didn't catch that" in result.stdout
    [path] = (tmp_path / "out").glob("*/*.json")
    record = json.loads(path.read_text())
    assert record["channel"] == "voice"
    assert record["status"] == "abandoned"  # the utterance files ran out
    first_error = record["errors"][0]
    assert (first_error["stage"], first_error["kind"]) == ("stt", "empty_transcript")
    assert record["metadata"]["models"]["stt"] == "fake-stt"
    assert record["metadata"]["models"]["tts"] == "fake-tts"
    spoken = sorted(p.name for p in replies.iterdir())
    assert spoken[:3] == ["reply-001.wav", "reply-002.wav", "reply-003.wav"]  # greeting, …
