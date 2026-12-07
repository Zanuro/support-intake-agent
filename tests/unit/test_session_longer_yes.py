"""A longer "yes" at the read-back is submitted by code (TASK-031).

Since TASK-017 code submits a plain yes (≤ 6 words) itself. A longer clear yes went to the model,
and the hosted model often answered it in prose without `submit_ticket`, so the customer was asked
to confirm again. Now, on a turn the model answered: a clear yes that left every required field as
read back is submitted by code; optional values added with it ("yes, and my email is …") are saved
(validated) and confirmed in the closing line; a changed required field gets a fresh read-back.
A busy or failed model turn still never submits (TASK-021)."""

import json
from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel, ModelResponse, RateLimitedError, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {
    "summary": "The customer reported a broken zipper.",
    "key_points": ["Sleeping bag zipper broke."],
    "customer_goal": "Get it fixed.",
    "next_action": "Review the ticket.",
}
ALL_FIELDS = {
    "order_number": "NG-264810",
    "description": "The zipper of my sleeping bag broke on the first night",
    "category": "damaged_item",
    "urgency": "medium",
}
FIRST = "Order NG-264810. The zipper of my sleeping bag broke on the first night, medium urgency."
LONG_YES = "Yes, that's all correct, thank you so much for the help"
SAVE_ALL = ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)])


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 6, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 2), timeout_s=5.0),
    )


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


async def test_a_long_clear_yes_the_model_answers_in_prose_is_submitted_by_code():
    model = FakeChatModel([SAVE_ALL, ModelResponse(text="You're welcome! Anything else?")])
    channel = ScriptedChannel([FIRST, LONG_YES])

    record = await runner(model).run(channel)

    assert (record.status, record.close_reason) == ("complete", "confirmed")
    assert record.ticket is not None and record.ticket.ticket_id == "TKT-1"
    assert "TKT-1" in channel.sent[-1]
    assert "Anything else" not in " ".join(channel.sent)  # the model's prose is never said


async def test_a_yes_with_an_email_the_model_saved_is_submitted_with_it_and_confirmed():
    model = FakeChatModel([SAVE_ALL, update(contact_email="dana@example.com")])
    channel = ScriptedChannel([FIRST, "Yes, and my email is dana@example.com"])

    record = await runner(model).run(channel)

    assert record.ticket is not None and record.ticket.contact_email == "dana@example.com"
    assert channel.sent[-1].startswith("We'll reach you at dana@example.com.")
    assert len(channel.sent) == 3  # greeting, read-back, closing: no second read-back


async def test_a_yes_with_an_email_the_model_only_acknowledged_is_saved_by_code():
    model = FakeChatModel(
        [SAVE_ALL, ModelResponse(text="Thanks, noted!"), ModelResponse(text="Thanks, noted!")]
    )
    channel = ScriptedChannel([FIRST, "Yes, and my email is dana@example.com"])

    record = await runner(model).run(channel)

    assert record.ticket is not None and record.ticket.contact_email == "dana@example.com"
    saved = [e for e in record.field_events if e.field == "contact_email" and e.accepted]
    assert [e.proposed for e in saved] == ["dana@example.com"]
    noted = [e for e in record.errors if e.kind == "correction_saved_by_code"]
    assert len(noted) == 1 and "contact_email" in noted[0].message


async def test_a_yes_with_a_name_the_model_saved_is_submitted_and_the_name_confirmed():
    model = FakeChatModel([SAVE_ALL, update(customer_name="Dana Whitfield")])
    channel = ScriptedChannel([FIRST, "Yes, and please put it under Dana Whitfield"])

    record = await runner(model).run(channel)

    assert record.ticket is not None and record.ticket.customer_name == "Dana Whitfield"
    assert "Dana Whitfield" in channel.sent[-1]


async def test_a_yes_that_changes_a_required_field_gets_a_fresh_read_back():
    model = FakeChatModel([SAVE_ALL, update(urgency="high"), ModelResponse(text="unused")])
    channel = ScriptedChannel([FIRST, "Yes, and the urgency is high actually", "yes"])

    record = await runner(model).run(channel)

    assert "with high urgency" in channel.sent[2] and "Is that all correct" in channel.sent[2]
    assert record.ticket is not None and record.ticket.urgency == "high"  # confirmed by "yes"


async def test_a_yes_with_an_invalid_email_is_not_submitted():
    model = FakeChatModel(
        [
            SAVE_ALL,
            update(contact_email="dana at example"),
            ModelResponse(text="That email doesn't look right. What is it?"),
        ]
    )
    channel = ScriptedChannel([FIRST, "Yes, and my email is dana at example"])

    record = await runner(model).run(channel)

    assert record.ticket is None
    assert channel.sent[2] == "That email doesn't look right. What is it?"


async def test_a_rate_limited_long_yes_never_submits_and_keeps_the_read_back_standing():
    limited = RateLimitedError("Rate limit reached (TPM)", retry_after_s=None)
    model = FakeChatModel([SAVE_ALL, limited, limited])
    channel = ScriptedChannel([FIRST, LONG_YES, "Yes, correct."])

    record = await runner(model).run(channel)

    assert channel.sent[2].startswith("The demo's AI has reached its shared usage limit")
    assert record.ticket is not None  # the next plain yes confirms the standing read-back
    assert sum("TKT-1" in reply for reply in channel.sent) == 1


async def test_a_yes_that_also_asked_the_knowledge_base_is_not_submitted_on_that_turn():
    search = ModelResponse(
        tool_calls=[ToolCall(name="search_knowledge_base", arguments={"query": "refund time"})]
    )
    model = FakeChatModel([SAVE_ALL, search, ModelResponse(text="I don't have that information.")])
    channel = ScriptedChannel([FIRST, "Yes that's right, and tell me how long refunds take"])

    record = await runner(model).run(channel)

    assert record.ticket is None  # the answer is said, then the ticket read back again
    assert "Is that all correct" in channel.sent[2]
