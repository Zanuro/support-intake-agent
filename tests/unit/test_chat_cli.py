"""The real entry point (`make chat` runs `python -m intake_agent`), offline with Fakes."""

import json
import os
import signal
import subprocess
import sys


def run_chat(tmp_path, stdin, **env):
    return subprocess.run(
        [sys.executable, "-m", "intake_agent"],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=tmp_path,  # no .env here: only the variables below apply
        env={**os.environ, "INTAKE_DATA_DIR": str(tmp_path / "out"), **env},
        timeout=30,
    )


def test_chat_with_fakes_collects_every_required_field_and_saves_the_record(tmp_path):
    answers = "NG-12\nng 123456\nThe tent pole snapped on first use\nbroken\nasap\nyes\n"
    result = run_chat(tmp_path, answers, INTAKE_USE_FAKES="true")

    assert result.returncode == 0, result.stderr
    assert "6 digits" in result.stdout
    [path] = (tmp_path / "out").glob("*/*.json")
    record = json.loads(path.read_text())
    assert record["status"] == "complete"
    assert record["ticket"]["order_number"] == "NG-123456"
    assert record["ticket"]["category"] == "damaged_item"
    assert record["ticket"]["urgency"] == "high"
    assert "a damaged item" in result.stdout  # read back before submitting
    assert record["ticket"]["ticket_id"] in result.stdout  # ticket id read back
    roles = [t["role"] for t in record["turns"]]
    assert roles == ["agent", *["customer", "agent"] * 6]
    assert path.parent.name == record["started_at"][:10]
    assert path.stem == record["conversation_id"]
    # offline, the Fake summary model builds its summary from the ticket details it is sent
    assert record["summary"]["generated_by"] == "llm"
    assert "Order number: NG-123456" in record["summary"]["key_points"]
    assert record["summary_error"] is None
    assert record["metadata"]["models"] == {"chat": "fake-scripted", "summary": "fake-scripted"}


# A closed loopback port: the connection is refused at once, nothing leaves the machine.
UNREACHABLE_OLLAMA = "http://127.0.0.1:9"


def test_real_model_with_ollama_not_running_exits_with_the_command_to_start_it(tmp_path):
    result = run_chat(tmp_path, "", INTAKE_USE_FAKES="false", INTAKE_OLLAMA_HOST=UNREACHABLE_OLLAMA)

    assert result.returncode == 2
    assert "Cannot start" in result.stderr
    assert "ollama serve" in result.stderr
    assert UNREACHABLE_OLLAMA in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "out").exists()


def test_invalid_setting_value_gives_a_labelled_startup_message(tmp_path):
    result = run_chat(tmp_path, "", INTAKE_USE_FAKES="maybe")

    assert result.returncode == 2
    assert "Invalid configuration" in result.stderr
    assert "INTAKE_USE_FAKES" in result.stderr
    assert "Traceback" not in result.stderr


def test_ctrl_c_at_the_prompt_exits_quietly_and_saves_an_abandoned_record(tmp_path):
    chat = subprocess.Popen(
        [sys.executable, "-m", "intake_agent"],
        stdin=subprocess.PIPE,  # kept open: the chat waits at the prompt
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "INTAKE_DATA_DIR": str(tmp_path / "out"), "INTAKE_USE_FAKES": "true"},
    )
    assert chat.stdout is not None
    assert chat.stdout.readline().startswith("agent> ")  # greeting printed, now at the prompt

    chat.send_signal(signal.SIGINT)
    _, stderr = chat.communicate(timeout=10)

    assert chat.returncode == 130
    assert "Traceback" not in stderr
    [path] = (tmp_path / "out").glob("*/*.json")
    assert json.loads(path.read_text())["status"] == "abandoned"


def test_summary_timeout_must_be_positive(tmp_path):
    result = run_chat(tmp_path, "", INTAKE_USE_FAKES="true", INTAKE_SUMMARY_TIMEOUT_S="0")

    assert result.returncode == 2
    assert "INTAKE_SUMMARY_TIMEOUT_S" in result.stderr
    assert "Traceback" not in result.stderr
