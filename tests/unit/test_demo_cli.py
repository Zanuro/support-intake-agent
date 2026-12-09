"""`make demo` (python -m intake_agent.demo): a missing tool or a non-local model stops it with a
labelled message and exit 2 before anything is recorded; kept runs become the video timeline, the
committed records and the page."""

import json
from pathlib import Path

import pytest

from intake_agent.demo.__main__ import EXIT_USAGE, assemble, main
from intake_agent.demo.recorder import Accepted, HeldRun
from intake_agent.demo.spec import DemoConversation
from intake_agent.demo.timeline import pair_audio
from intake_agent.domain.record import ConversationRecord
from intake_agent.speech import Audio
from intake_agent.speech.audio import write_wav

AT = "2026-12-06T10:00:00Z"


@pytest.fixture
def local_stack(monkeypatch):
    """The environment `make demo` sets (env vars are configuration, not code under test)."""
    monkeypatch.setenv("INTAKE_USE_FAKES", "false")
    monkeypatch.setenv("INTAKE_LLM_PROVIDER", "ollama")


def no_hold(settings):
    raise AssertionError("nothing may be recorded")


def test_without_say_or_ffmpeg_the_demo_stops_before_recording_with_exit_2(local_stack, capsys):
    code = main(["--work", "w", "--site", "s"], find_tool=lambda name: None, hold_for=no_hold)

    assert code == EXIT_USAGE
    err = capsys.readouterr().err
    assert "macOS `say`" in err and "ffmpeg" in err


def test_the_demo_is_recorded_on_the_local_stack_only(monkeypatch, capsys):
    monkeypatch.setenv("INTAKE_USE_FAKES", "false")
    monkeypatch.setenv("INTAKE_LLM_PROVIDER", "openai_compatible")

    code = main(["--work", "w", "--site", "s"], find_tool=lambda name: name, hold_for=no_hold)

    assert code == EXIT_USAGE
    assert "local open-source stack" in capsys.readouterr().err


def test_offline_fakes_are_refused_too(monkeypatch, capsys):
    monkeypatch.setenv("INTAKE_USE_FAKES", "true")

    code = main(["--work", "w", "--site", "s"], find_tool=lambda name: name, hold_for=no_hold)

    assert code == EXIT_USAGE
    assert "INTAKE_USE_FAKES=false" in capsys.readouterr().err


def test_an_unknown_conversation_name_is_a_usage_error(local_stack, capsys):
    code = main(
        ["--work", "w", "--site", "s", "--only", "nope"],
        find_tool=lambda name: name,
        hold_for=no_hold,
    )

    assert code == EXIT_USAGE
    assert "Unknown demo conversation: nope" in capsys.readouterr().err


CONVERSATION = DemoConversation.model_validate(
    {
        "name": "happy_path",
        "title": "Happy path",
        "shows": ["A ticket"],
        "spoken": ["Yes."],
        "expected": {"status": "complete", "close_reasons": ["confirmed"]},
    }
)


def kept_run(tmp_path: Path) -> Accepted:
    """A kept run on disk as the recorder leaves it: record file and WAVs (0.5 s each)."""
    record = ConversationRecord.model_validate(
        {
            "conversation_id": "c1",
            "channel": "voice",
            "status": "complete",
            "close_reason": "confirmed",
            "started_at": AT,
            "turns": [
                {"index": 0, "role": "agent", "text": "Hi.", "at": AT},
                {"index": 1, "role": "customer", "text": "Yes.", "at": AT},
                {"index": 2, "role": "agent", "text": "Done.", "at": AT},
            ],
            "metadata": {
                "app_version": "1",
                "prompt_version": "1",
                "models": {"chat": "qwen3:8b"},
                "caps": {},
            },
        }
    )
    record_path = tmp_path / "run" / "record.json"
    record_path.parent.mkdir(parents=True)
    record_path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    audio = [tmp_path / "run" / name for name in ("01.wav", "reply-001.wav", "reply-002.wav")]
    for path in audio:
        write_wav(path, Audio(pcm=b"\x00\x00" * 8000, sample_rate=16000))
    run = HeldRun(record=record, record_path=record_path, clips=audio[:1], replies=audio[1:])
    beats = pair_audio(record, run.clips, run.replies)
    return Accepted(name="happy_path", attempt=2, attempts_allowed=4, run=run, beats=beats)


def test_kept_runs_become_the_timeline_the_committed_record_and_the_page(tmp_path):
    accepted = kept_run(tmp_path)
    work, site = tmp_path / "work", tmp_path / "site"
    (work / "happy_path").mkdir(parents=True)
    (work / "happy_path" / "accepted.json").write_text(accepted.model_dump_json(), "utf-8")

    assemble([CONVERSATION], work=work, site=site)

    timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
    assert [s["kind"] for s in timeline["segments"]] == ["title", "turn", "turn", "turn"]
    assert timeline["segments"][1]["seconds"] == pytest.approx(1.1)  # 0.5 s audio + pause
    assert timeline["contents"] == ["Happy path"]
    assert {s["name"] for s in timeline["segments"]} == {"happy_path"}
    stored = site / "records" / "happy_path.json"
    assert stored.read_bytes() == accepted.run.record_path.read_bytes()  # copied, not rewritten
    page = (site / "index.html").read_text(encoding="utf-8")
    assert "recorded on attempt 2" in page and "records/happy_path.json" in page


def test_assembling_before_a_conversation_was_recorded_names_it(tmp_path):
    from intake_agent.demo.__main__ import MissingRunError

    with pytest.raises(MissingRunError, match="happy_path has no kept run"):
        assemble([CONVERSATION], work=tmp_path / "work", site=tmp_path / "site")


def test_a_site_folder_that_cannot_be_written_is_a_labelled_failure(local_stack, tmp_path, capsys):
    accepted = kept_run(tmp_path)
    work = tmp_path / "work"
    (work / "happy_path").mkdir(parents=True)
    (work / "happy_path" / "accepted.json").write_text(accepted.model_dump_json(), "utf-8")
    spec = tmp_path / "demo.json"
    spec.write_text(json.dumps({"conversations": [CONVERSATION.model_dump(mode="json")]}), "utf-8")
    blocked = tmp_path / "site"
    blocked.write_text("a file, not a folder", encoding="utf-8")

    async def unused(conversation, folder, *, memory_from=None):
        raise AssertionError("nothing to record")

    code = main(
        ["--work", str(work), "--site", str(blocked), "--spec", str(spec), "--no-record"],
        find_tool=lambda name: name,
        hold_for=lambda settings: unused,
    )

    assert code == 1
    assert "Demo not built: cannot write" in capsys.readouterr().err


# --- the returning customer (TASK-027) ---------------------------------------------------------

BACK = CONVERSATION.model_copy(update={"name": "back", "returns_after": "happy_path"})


def test_redoing_an_earlier_conversation_redoes_the_one_that_returns_after_it():
    """Its recall and link name the earlier run's ticket, so a new earlier run makes it stale."""
    from intake_agent.demo.__main__ import chosen

    everything = [CONVERSATION, BACK]

    assert [c.name for c in chosen(everything, ["happy_path"])] == ["happy_path", "back"]
    assert [c.name for c in chosen(everything, ["back"])] == ["back"]
    assert [c.name for c in chosen(everything, None)] == ["happy_path", "back"]


def spec_with_both(tmp_path: Path) -> Path:
    spec = tmp_path / "demo.json"
    conversations = [c.model_dump(mode="json") for c in (CONVERSATION, BACK)]
    spec.write_text(json.dumps({"conversations": conversations}), encoding="utf-8")
    return spec


def keep(work: Path, accepted: Accepted) -> None:
    (work / accepted.name).mkdir(parents=True, exist_ok=True)
    (work / accepted.name / "accepted.json").write_text(accepted.model_dump_json(), "utf-8")


def test_a_returning_conversation_starts_from_the_memory_of_the_earlier_kept_run(
    local_stack, tmp_path, capsys
):
    work = tmp_path / "work"
    earlier = kept_run(tmp_path)
    memory = tmp_path / "run" / "memory"
    memory.mkdir()
    keep(
        work,
        earlier.model_copy(update={"run": earlier.run.model_copy(update={"memory_dir": memory})}),
    )
    started_from = []

    async def hold(conversation, folder, *, memory_from=None):
        started_from.append(memory_from)
        return earlier.run  # recalls nothing: judged a failed attempt

    code = main(
        [
            "--work",
            str(work),
            "--site",
            str(tmp_path / "site"),
            "--spec",
            str(spec_with_both(tmp_path)),
            "--only",
            "back",
            "--attempts",
            "1",
        ],
        find_tool=lambda name: name,
        hold_for=lambda settings: hold,
    )

    assert started_from == [memory]
    assert code == 1
    assert (
        "recall: recalled nothing, expected the earlier conversation c1" in capsys.readouterr().err
    )


def test_an_earlier_kept_run_without_its_memory_is_a_labelled_failure(
    local_stack, tmp_path, capsys
):
    """E.g. kept before memory was recorded: the returning customer could only recall nothing."""
    work = tmp_path / "work"
    keep(work, kept_run(tmp_path))

    async def hold(conversation, folder, *, memory_from=None):
        raise AssertionError("nothing may be recorded")

    code = main(
        [
            "--work",
            str(work),
            "--site",
            str(tmp_path / "site"),
            "--spec",
            str(spec_with_both(tmp_path)),
            "--only",
            "back",
        ],
        find_tool=lambda name: name,
        hold_for=lambda settings: hold,
    )

    assert code == 1
    err = capsys.readouterr().err
    assert "back returns after happy_path, whose kept run has no memory folder" in err
    assert "make demo ONLY=happy_path" in err
