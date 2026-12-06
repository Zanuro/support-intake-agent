"""The scenario runner builds the real session through the factory, replays a scenario and judges
the record it stored on disk. Here the factory picks the offline Fakes (INTAKE_USE_FAKES), so the
whole path runs without a model; the integration lane runs the same code on the real one."""

from contextlib import asynccontextmanager
from pathlib import Path

from intake_agent.config import Settings
from intake_agent.domain.record import ChannelKind, ConversationRecord
from intake_agent.factory import StartupError
from intake_agent.llm import ChatModelUnavailableError
from intake_agent.scenarios.runner import run_scenario
from intake_agent.scenarios.spec import Expected, Scenario

# The unscripted Fake model proposes each answer as the field it asked for, in asking order.
FAKE_FRIENDLY = Scenario(
    name="fake_happy_path",
    about="One field per turn, then yes.",
    customer=[
        "NG-123456",
        "The tent pole snapped the first time I set it up",
        "broken",
        "asap",
        "yes",
    ],
    expected=Expected.model_validate(
        {
            "status": "complete",
            "close_reasons": ["confirmed"],
            "fields": {"order_number": "NG-123456", "category": "damaged_item", "urgency": "high"},
            "present": ["description"],
            "missing": [],
        }
    ),
)


def stored_record(path):
    return ConversationRecord.model_validate_json(Path(path).read_text())


def offline(tmp_path):
    return Settings(
        use_fakes=True, data_dir=tmp_path / "records", fallback_data_dir=tmp_path / "fallback"
    )


async def test_a_scenario_whose_stored_record_matches_passes_and_says_where_the_record_is(tmp_path):
    result = await run_scenario(FAKE_FRIENDLY, offline(tmp_path))

    assert result.outcome == "passed", result.problems
    assert result.problems == []
    assert result.customer_turns == 5
    assert result.model == "fake-scripted"
    stored = stored_record(result.record_path)
    assert stored.status == "complete" and stored.ticket is not None


def opener_failing_with(error):
    """Stands in for `open_session_runner` when the model can't be opened or the run breaks."""

    @asynccontextmanager
    async def open_runner(settings):
        raise error
        yield  # an async generator, like the real one

    return open_runner


async def test_a_missing_model_runtime_skips_the_scenario_with_a_labelled_reason(tmp_path):
    down = StartupError(ChatModelUnavailableError("Ollama is not running. Fix: `ollama serve`"))

    result = await run_scenario(
        FAKE_FRIENDLY, offline(tmp_path), open_runner=opener_failing_with(down)
    )

    assert result.outcome == "skipped"
    assert result.problems == [
        "local model runtime unavailable — Ollama is not running. Fix: `ollama serve`"
    ]


async def test_a_crash_inside_a_scenario_is_a_failure_naming_the_error_not_a_traceback(tmp_path):
    broken = opener_failing_with(RuntimeError("the session broke"))

    result = await run_scenario(FAKE_FRIENDLY, offline(tmp_path), open_runner=broken)

    assert result.outcome == "failed"
    assert result.problems == ["crashed: RuntimeError: the session broke"]


async def test_a_record_that_could_not_be_stored_is_a_failure_with_the_reason(tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    settings = Settings(use_fakes=True, data_dir=blocker, fallback_data_dir=blocker)

    result = await run_scenario(FAKE_FRIENDLY, settings)

    assert result.outcome == "failed"
    assert result.problems == [
        f"crashed: RecordNotSavedError: the record was not saved to {blocker}"
    ]


SPOKEN = FAKE_FRIENDLY.model_copy(update={"spoken": FAKE_FRIENDLY.customer})


async def test_a_voice_scenario_without_the_say_tool_is_skipped_with_a_labelled_reason(tmp_path):
    result = await run_scenario(
        SPOKEN, offline(tmp_path), channel=ChannelKind.VOICE, say_command="no-such-say-tool"
    )

    assert result.outcome == "skipped"
    assert result.channel == "voice"
    [reason] = result.problems
    assert reason.startswith("local model runtime unavailable — voice scenarios need macOS `say`")


async def test_a_scenario_without_spoken_lines_cannot_run_on_voice_and_says_why(tmp_path):
    result = await run_scenario(FAKE_FRIENDLY, offline(tmp_path), channel=ChannelKind.VOICE)

    assert result.outcome == "failed"
    assert result.problems == [
        "crashed: NotVoiceCapableError: scenario fake_happy_path has no spoken lines"
    ]


RETURNING = Scenario.model_validate(
    {
        "name": "fake_returning_customer",
        "about": "The same order number as an earlier conversation: recalled, then linked.",
        "earlier": [{"customer": FAKE_FRIENDLY.customer, "expected": FAKE_FRIENDLY.expected}],
        "customer": ["NG-123456", "Yes, it's the same issue, the pole is still broken"],
        "expected": {
            "status": "abandoned",
            "close_reasons": ["input_ended"],
            "fields": {"order_number": "NG-123456"},
            "recalled": True,
            "linked": True,
        },
    }
)


async def test_earlier_conversations_share_one_memory_with_the_scenarios_conversation(tmp_path):
    result = await run_scenario(RETURNING, offline(tmp_path))

    assert result.outcome == "passed", result.problems
    stored = stored_record(result.record_path)
    assert stored.recall is not None and stored.related_ticket_ids


async def test_every_scenario_run_starts_with_an_empty_memory(tmp_path):
    first = await run_scenario(RETURNING, offline(tmp_path))
    second = await run_scenario(RETURNING, offline(tmp_path))

    assert (first.outcome, second.outcome) == ("passed", "passed")
    assert len(stored_record(second.record_path).recall.contacts) == 1  # not run 1's notes


async def test_an_earlier_conversation_that_went_wrong_fails_the_scenario_naming_it(tmp_path):
    wrong = RETURNING.model_copy(
        update={
            "earlier": [
                RETURNING.earlier[0].model_copy(
                    update={"expected": RETURNING.expected}  # expects abandoned: it completes
                )
            ]
        }
    )

    result = await run_scenario(wrong, offline(tmp_path))

    assert result.outcome == "failed"
    assert "earlier 1: status: complete, expected abandoned" in result.problems
