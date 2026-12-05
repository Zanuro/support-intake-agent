"""PRD contract 10: raw customer text, emails and names never reach the logs above debug level."""

import json
import logging
from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import ChatModelTimeoutError, FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

NAME = "Ana Silva"
EMAIL = "ana.silva@example.com"
DESCRIPTION = "the tent pole snapped on the first night"
SAID = f"I'm {NAME}, {EMAIL}. Order NG-123456: {DESCRIPTION}"
PII = [NAME, EMAIL, DESCRIPTION, "NG-123456", SAID]


async def test_a_conversation_full_of_failures_logs_them_without_customer_text_at_info(caplog):
    unreadable = ToolCall(
        name="update_ticket", arguments={}, parse_error=f"not valid JSON: {{'email': '{EMAIL}'"
    )
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[unreadable]),
            ModelResponse(text="Sorry, could you repeat that?"),
            ChatModelTimeoutError("no answer from Ollama in time"),
            ChatModelTimeoutError("no answer from Ollama in time"),
        ]
    )
    runner = SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(fail_with=StorageError("disk full")),
        clock=FakeClock(datetime(2026, 12, 5, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps({"bad": SAID})]), timeout_s=5),
    )

    with caplog.at_level(logging.DEBUG):
        await runner.run(ScriptedChannel([SAID, SAID]))

    shown = [r for r in caplog.records if r.levelno >= logging.INFO]
    assert {"malformed_tool_call", "timeout", "write_failed", "summary_invalid"} <= {
        getattr(r, "kind", None) for r in shown
    }
    for record in shown:
        message = record.getMessage()
        assert not any(value in message for value in PII), message
    debug_detail = " ".join(r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG)
    assert EMAIL in debug_detail  # the detail is still there for a developer at debug level


async def test_outages_are_warnings_but_ordinary_model_slips_are_info(caplog):
    submit = ModelResponse(tool_calls=[ToolCall(name="submit_ticket", arguments={})])
    model = FakeChatModel(
        [submit, ModelResponse(text="Which order?"), *[ChatModelTimeoutError("slow")] * 2]
    )
    runner = SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 5, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(), timeout_s=5),
    )

    with caplog.at_level(logging.DEBUG):
        await runner.run(ScriptedChannel(["submit it", "hello?"]))

    levels = {getattr(r, "kind", None): r.levelname for r in caplog.records if r.levelno > 10}
    assert levels == {"submit_refused": "INFO", "timeout": "WARNING"}
