"""The extraction suite judges what one first turn stored against a labelled case."""

from contextlib import asynccontextmanager

from intake_agent.config import Settings
from intake_agent.domain.ticket import FieldResult, TicketDraft
from intake_agent.evals.datasets import ExtractionCase, ExtractionDataset
from intake_agent.evals.extraction import judge_case, run_extraction
from intake_agent.factory import Models, StartupError
from intake_agent.llm import FakeChatModel, ModelNotFoundError, ModelResponse, ToolCall


def case(**fields):
    return ExtractionCase.model_validate({"id": "c", "utterance": "u", **fields})


def test_a_stored_draft_matching_the_labels_has_no_problems_and_free_text_matches_any_value():
    labelled = case(expected={"order_number": "NG-482913", "description": "*"})
    draft = TicketDraft(order_number="NG-482913", description="The pole snapped")

    judged = judge_case(labelled, draft, [])

    assert judged.problems == []
    outcomes = {o.field: o for o in judged.outcomes}
    assert outcomes["description"].predicted == outcomes["description"].expected == "*"
    assert outcomes["urgency"].expected is outcomes["urgency"].predicted is None


def test_an_invalid_value_kept_out_by_a_refusal_counts_as_rejected_and_one_stored_as_a_problem():
    labelled = case(invalid={"order_number": "NG-12345", "contact_email": "ana(at)x"})
    refused = FieldResult(field="order_number", proposed="NG-12345", accepted=False)
    draft = TicketDraft(contact_email="ana@x.com")  # the model "fixed" the email: stored anyway

    judged = judge_case(labelled, draft, [refused])

    assert judged.invalid_total == 2
    assert judged.invalid_kept_out == 1
    assert judged.invalid_refused_by_code == 1
    assert judged.problems == [
        "contact_email: stored 'ana@x.com', expected nothing",
        "contact_email: invalid value 'ana(at)x' was not kept out",
    ]


def models_from(chat):
    """Stands in for `factory.open_models`: the suite gets this chat model."""

    @asynccontextmanager
    async def open_models(settings):
        yield Models(chat=chat, summary=FakeChatModel())

    return open_models


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


def dataset(*cases):
    return ExtractionDataset(version=1, cases=list(cases))


async def test_each_case_is_one_first_turn_through_the_agent_and_scores_come_per_field():
    scripted = FakeChatModel(
        [
            update(order_number="NG-482913"),  # case 1: right
            ModelResponse(text="Thanks! What went wrong?"),
            update(urgency="critical"),  # case 2: labelled high
            ModelResponse(text="Noted."),
        ]
    )
    cases = dataset(
        case(id="right", utterance="My order is NG-482913", expected={"order_number": "NG-482913"}),
        case(id="wrong", utterance="I leave tomorrow", expected={"urgency": "high"}),
    )

    result = await run_extraction(cases, Settings(), open_models=models_from(scripted))

    assert result.status == "ran" and result.cases == 2
    assert result.metric("micro_f1").value == 0.5  # tp 1, fp 1, fn 1
    assert result.metric("micro_precision").value == result.metric("micro_recall").value == 0.5
    assert result.metric("case_accuracy").value == 0.5
    [failure] = result.failures
    assert failure.case == "wrong"
    assert failure.detail == "urgency: stored 'critical', expected 'high'"
    per_field = next(t for t in result.tables if t.title == "Per field")
    assert ["order_number", "1", "0", "0", "1.00", "1.00", "1.00"] in per_field.rows


def models_failing_with(error):
    @asynccontextmanager
    async def open_models(settings):
        raise error
        yield  # an async generator, like the real one

    return open_models


async def test_a_missing_model_runtime_skips_the_suite_with_a_labelled_reason():
    down = StartupError(ModelNotFoundError("Model qwen3:4b is not pulled. Fix: `ollama pull`"))

    result = await run_extraction(
        dataset(case(utterance="hi")), Settings(), open_models=models_failing_with(down)
    )

    assert result.status == "skipped"
    assert result.skip_reason == (
        "local model runtime unavailable — Model qwen3:4b is not pulled. Fix: `ollama pull`"
    )


class BreaksOn:
    """A chat model that crashes (not a model error the agent handles) on one message."""

    model_id = "breaks-on"

    def __init__(self, utterance):
        self.utterance = utterance

    async def complete(self, messages, tools):
        if messages[-1].content == self.utterance:
            raise RuntimeError("tokenizer exploded")
        return update(order_number="NG-482913")  # then the call cap ends the turn


async def test_a_case_that_crashes_is_a_recorded_failure_and_the_other_cases_still_run():
    cases = dataset(
        case(id="boom", utterance="boom", expected={"order_number": "NG-482913"}),
        case(id="fine", utterance="NG-482913", expected={"order_number": "NG-482913"}),
    )

    result = await run_extraction(cases, Settings(), open_models=models_from(BreaksOn("boom")))

    assert result.cases == 2
    assert [(f.case, f.detail) for f in result.failures] == [
        ("boom", "crashed: RuntimeError: tokenizer exploded")
    ]
    assert result.metric("case_accuracy").detail == "1/2"


async def test_the_invalid_value_rejection_rate_counts_invalid_values_kept_out_of_the_draft():
    scripted = FakeChatModel(
        [
            update(order_number="NG-12345"),  # refused by code (wrong length)
            ModelResponse(text="That needs 6 digits."),
            update(contact_email="ana@example.com"),  # the model "repaired" it: stored
            ModelResponse(text="Noted."),
        ]
    )
    cases = dataset(
        case(id="short", utterance="NG-12345", invalid={"order_number": "NG-12345"}),
        case(
            id="email",
            utterance="ana(at)example.com, ana@example.com",
            invalid={"contact_email": "ana(at)example.com"},
            ignore=["contact_email"],
        ),
    )

    result = await run_extraction(cases, Settings(), open_models=models_from(scripted))

    rejection = result.metric("invalid_rejection_rate")
    assert rejection.value == 0.5
    assert rejection.detail == "1/2 kept out (1 refused by code)"


async def test_a_spanish_first_turn_gets_the_language_the_session_would_decide_for_it():
    scripted = FakeChatModel()
    cases = dataset(
        case(id="es", utterance="Hola, mi pedido llegó roto y la tienda está rota.", language="es"),
        case(id="en", utterance="Hi, my tent arrived broken."),
    )

    await run_extraction(cases, Settings(), open_models=models_from(scripted))

    # the state brief just before the customer's message, as `make chat` sends it
    briefs = {request[3].content: request[2].content for request in scripted.requests}
    assert "Reply language: Spanish" in briefs["Hola, mi pedido llegó roto y la tienda está rota."]
    assert "Reply language" not in briefs["Hi, my tent arrived broken."]


async def test_the_extraction_suite_reports_each_language_side_by_side():
    scripted = FakeChatModel(
        [
            update(order_number="NG-482913"),
            ModelResponse(text="Noted."),
            ModelResponse(text="¿Qué pasó?"),
        ]
    )
    cases = dataset(
        case(id="en", utterance="My order is NG-482913", expected={"order_number": "NG-482913"}),
        case(
            id="es",
            utterance="Mi pedido es NG-482913",
            language="es",
            expected={"order_number": "NG-482913"},
        ),
    )

    result = await run_extraction(cases, Settings(), open_models=models_from(scripted))

    by_language = next(t for t in result.tables if t.title == "By language")
    assert by_language.rows == [
        ["en", "1", "1.00", "1.00", "1.00", "1/1", "0/0"],
        ["es", "1", "1.00", "1.00", "1.00", "1/1", "0/0"],
    ]


async def test_extraction_scores_the_values_the_session_recovers_when_the_model_omits_them():
    cases = dataset(
        case(
            id="missed",
            utterance="My name is Ana, my order is NG-482913.",
            expected={"order_number": "NG-482913", "customer_name": "Ana"},
        )
    )
    model = FakeChatModel([ModelResponse(text="What's your order number?")] * 2)
    result = await run_extraction(cases, Settings(), open_models=models_from(model))
    assert result.metric("case_accuracy").value == 1
