"""The real entry point (`make chat` runs `python -m intake_agent`), offline with Fakes."""

import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import threading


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


OFFLINE_TICKET = "ng 123456\nThe tent pole snapped on first use\nbroken\nasap\nyes\n"


def test_unwritable_data_dir_saves_to_the_fallback_dir_and_says_where(tmp_path):
    not_a_dir = tmp_path / "data-is-a-file"
    not_a_dir.write_text("")
    fallback = tmp_path / "fallback"

    result = run_chat(
        tmp_path,
        OFFLINE_TICKET,
        INTAKE_USE_FAKES="true",
        INTAKE_DATA_DIR=str(not_a_dir),
        INTAKE_FALLBACK_DATA_DIR=str(fallback),
    )

    assert result.returncode == 0, result.stderr
    [path] = fallback.glob("*/*.json")
    record = json.loads(path.read_text())
    assert record["status"] == "complete"
    assert [e["kind"] for e in record["errors"]] == ["write_failed", "saved_to_fallback"]
    assert str(path) in result.stdout  # the customer is told where it went
    assert "Traceback" not in result.stderr


def test_with_no_writable_store_the_record_is_printed_to_stderr_so_it_is_not_lost(tmp_path):
    not_a_dir = tmp_path / "data-is-a-file"
    not_a_dir.write_text("")

    result = run_chat(
        tmp_path,
        OFFLINE_TICKET,
        INTAKE_USE_FAKES="true",
        INTAKE_DATA_DIR=str(not_a_dir),
        INTAKE_FALLBACK_DATA_DIR=str(not_a_dir),
    )

    assert result.returncode == 1
    assert "couldn't save" in result.stdout
    label, dump = result.stderr.split("so it is not lost:\n")
    assert "Could not save the conversation record" in label
    assert "WARNING" in label and "write_failed" in label  # the failures were logged
    record = json.loads(dump)
    assert record["status"] == "complete" and record["ticket"]["order_number"] == "NG-123456"
    assert "Traceback" not in result.stderr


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


def test_real_model_with_ollama_not_answering_exits_with_a_labelled_fix(tmp_path):
    with socket.socket() as silent:  # accepts the connection (backlog) but never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        host = f"http://127.0.0.1:{silent.getsockname()[1]}"
        result = run_chat(
            tmp_path,
            "",
            INTAKE_USE_FAKES="false",
            INTAKE_OLLAMA_HOST=host,
            INTAKE_LLM_TIMEOUT_S="0.3",
        )

    assert result.returncode == 2
    assert "Cannot start" in result.stderr
    assert "did not answer within 0.3 s" in result.stderr
    assert "ollama serve" in result.stderr and "INTAKE_LLM_TIMEOUT_S" in result.stderr
    assert host in result.stderr
    assert "Traceback" not in result.stderr


class _FailingOllama(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(500)
        self.end_headers()
        self.wfile.write(b'{"error": "out of memory"}')

    def log_message(self, format, *args):  # keep the test output clean
        pass


def test_real_model_with_ollama_answering_errors_exits_with_a_labelled_fix(tmp_path):
    server = http.server.HTTPServer(("127.0.0.1", 0), _FailingOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        result = run_chat(tmp_path, "", INTAKE_USE_FAKES="false", INTAKE_OLLAMA_HOST=host)
    finally:
        server.shutdown()
        server.server_close()

    assert result.returncode == 2
    assert "Cannot start" in result.stderr and "out of memory" in result.stderr
    assert "Fix: restart it with `ollama serve`" in result.stderr
    assert host in result.stderr
    assert "Traceback" not in result.stderr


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
    assert chat.stdout.readline().startswith("agent> ")  # greeting printed
    # Wait for the prompt itself: right after the greeting the opening may still be saving, and
    # a Ctrl-C there is not "at the prompt" (it made this test flaky under load).
    assert chat.stdout.read(len("you> ")) == "you> "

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


def test_output_piped_into_a_reader_that_quits_ends_quietly_and_saves_the_record(tmp_path):
    chat = subprocess.Popen(
        [sys.executable, "-m", "intake_agent"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "INTAKE_DATA_DIR": str(tmp_path / "out"), "INTAKE_USE_FAKES": "true"},
    )
    assert chat.stdin is not None and chat.stdout is not None and chat.stderr is not None
    assert chat.stdout.readline().startswith("agent> ")
    chat.stdout.close()  # like `| head -1`: the reader is gone

    chat.stdin.write(OFFLINE_TICKET)
    chat.stdin.close()
    stderr = chat.stderr.read()
    chat.stderr.close()
    chat.wait(timeout=10)

    assert "Traceback" not in stderr and "BrokenPipeError" not in stderr
    [path] = (tmp_path / "out").glob("*/*.json")
    record = json.loads(path.read_text())
    assert (record["status"], record["close_reason"]) == ("abandoned", "input_ended")
    assert record["errors"][0]["kind"] == "output_closed"
    assert record["summary"] is not None


def test_a_missing_knowledge_base_folder_stops_chat_with_a_labelled_message(tmp_path):
    result = run_chat(
        tmp_path, "", INTAKE_USE_FAKES="true", INTAKE_KNOWLEDGE_DIR=str(tmp_path / "nowhere")
    )

    assert result.returncode == 2
    assert result.stderr.startswith("Cannot start: Knowledge base folder")
    assert "INTAKE_KNOWLEDGE_DIR" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "out").exists()  # nothing written


def test_offline_chat_answers_a_refund_question_from_the_knowledge_base(tmp_path):
    result = run_chat(
        tmp_path, f"How long do refunds take?\n{OFFLINE_TICKET}", INTAKE_USE_FAKES="true"
    )

    assert result.returncode == 0, result.stderr
    assert 'From our "Refund policy" article' in result.stdout
    [path] = (tmp_path / "out").glob("*/*.json")
    record = json.loads(path.read_text())
    assert record["status"] == "complete"
    assert record["kb_lookups"][0]["article_ids"][0] == "refund-policy"


def test_a_second_chat_with_the_same_order_number_hears_about_the_first_ticket(tmp_path):
    memory = {"INTAKE_MEMORY": "files", "INTAKE_MEMORY_DIR": str(tmp_path / "memory")}
    first = run_chat(tmp_path, OFFLINE_TICKET, INTAKE_USE_FAKES="true", **memory)
    [path] = (tmp_path / "out").glob("*/*.json")
    ticket_id = json.loads(path.read_text())["ticket"]["ticket_id"]
    assert first.returncode == 0, first.stderr

    second = run_chat(
        tmp_path,
        "NG-123456\nYes, the same issue, the pole is still broken\n",
        INTAKE_USE_FAKES="true",
        **memory,
    )

    assert second.returncode == 0, second.stderr
    assert f"I see you contacted us earlier today about a damaged item: ticket {ticket_id}" in (
        second.stdout
    )
    assert "Is this about the same issue, or something new?" in second.stdout
    records = [json.loads(p.read_text()) for p in (tmp_path / "out").glob("*/*.json")]
    [linked] = [r for r in records if r["related_ticket_ids"]]
    assert linked["related_ticket_ids"] == [ticket_id]


def test_a_hosted_memory_without_its_url_stops_chat_with_a_labelled_message(tmp_path):
    result = run_chat(
        tmp_path,
        "",
        INTAKE_USE_FAKES="true",
        INTAKE_MEMORY="upstash",
        UPSTASH_REDIS_REST_URL="",
        KV_REST_API_URL="",
    )

    assert result.returncode == 2
    assert result.stderr.startswith(
        "Cannot start: INTAKE_MEMORY=upstash needs the store's REST URL"
    )
    assert "Traceback" not in result.stderr
