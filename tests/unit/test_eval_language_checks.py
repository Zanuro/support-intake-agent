"""Language suite judgements (TASK-030): pure functions over labelled turns, extraction
judgements, stored records, summaries and transcripts, reported per language (en / es / pt)."""

from datetime import UTC, datetime

from intake_agent.agent.messages import Line, line
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.language import Language
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    KbLookup,
    Metadata,
    Speaker,
    Turn,
)
from intake_agent.evals.datasets import (
    DetectionCase,
    ExtractionCase,
    LanguageClip,
    LanguageKnowledgeConversation,
)
from intake_agent.evals.extraction import CaseJudgement
from intake_agent.evals.language_checks import (
    ClipHeard,
    detection_part,
    extraction_part,
    judge_detection,
    judge_knowledge_language,
    judge_reply_language,
    speech_part,
    summary_in_english,
)
from intake_agent.evals.metrics import FieldOutcome
from intake_agent.knowledge import Article, Section

AT = datetime(2026, 1, 1, tzinfo=UTC)


def detection(case_id, text, label, context="en", tags=(), heard_as=None):
    return DetectionCase.model_validate(
        {
            "id": case_id,
            "text": text,
            "label": label,
            "context": context,
            "tags": list(tags),
            "heard_as": heard_as,
        }
    )


def metrics(part):
    return {m.key: (m.value, m.detail) for m in part.metrics}


def table(part, title):
    return next(t for t in part.tables if t.title == title)


def test_a_turn_is_right_unclear_or_wrong_and_the_sticky_conversation_language_is_judged_too():
    verdicts = judge_detection(
        [
            detection("es_sentence", "Hola, mi pedido NG-482913 llegó roto.", "es"),
            detection("es_short", "sí", "es", context="es", tags=["short"]),
            detection("order_only", "NG-482913", None, context="pt"),
            detection("es_clear_missed", "Me cobraron dos veces el mismo pedido.", "es"),
        ]
    )

    by_id = {v.case.id: v for v in verdicts}
    assert by_id["es_sentence"].right and by_id["es_sentence"].after == "es"
    assert not by_id["es_short"].right and by_id["es_short"].sticky_right  # stays es
    assert by_id["order_only"].right and by_id["order_only"].after == "pt"  # never flips
    missed = by_id["es_clear_missed"]
    assert missed.detected is None and not missed.wrong_language and not missed.sticky_right


def test_voice_turns_use_whispers_language_when_the_turn_has_two_words_or_more():
    yes, ok = judge_detection(
        [
            detection("yes", "sí, correcto", "es", heard_as="es"),
            detection("ok", "ok", None, heard_as="es"),
        ]
    )

    assert yes.detected == "es" and yes.right
    assert ok.detected is None and ok.after == "en"


def test_the_detection_part_reports_accuracy_per_language_a_confusion_matrix_and_each_miss():
    part = detection_part(
        judge_detection(
            [
                detection("en_sentence", "The zipper on my sleeping bag broke.", "en"),
                detection("es_sentence", "La estufa de camping pierde gas por la válvula.", "es"),
                detection("es_short", "sí", "es", context="es", tags=["short"]),
                detection("es_missed", "Me cobraron dos veces el mismo pedido.", "es"),
                detection("pt_sentence", "O zíper do meu saco de dormir quebrou.", "pt"),
                detection("order_only", "NG-482913", None, context="es"),
            ]
        )
    )

    found = metrics(part)
    assert found["detection_turn_accuracy"] == (4 / 6, "4/6")
    assert found["detection_conversation_accuracy"] == (5 / 6, "5/6")
    assert found["detection_wrong_language"] == (0.0, "0/6")
    assert found["detection_clear_es"] == (0.5, "1/2")  # the short "sí" isn't a clear case
    assert found["detection_clear_en"] == (1.0, "1/1")
    assert found["detection_no_language_unclear"] == (1.0, "1/1")
    by_language = table(part, "Detection by language")
    assert by_language.columns[:5] == ["label", "N", "right", "unclear (kept)", "other language"]
    assert by_language.rows[1][:5] == ["es", "3", "1", "2", "0"]
    confusion = table(part, "Confusion matrix (rows: label, columns: detected)")
    assert confusion.columns == ["label", "en", "es", "pt", "unclear"]
    assert confusion.rows == [
        ["en", "1", "0", "0", "0"],
        ["es", "0", "1", "0", "2"],
        ["pt", "0", "0", "1", "0"],
        ["none", "0", "0", "0", "1"],
    ]
    details = {f.case: f.detail for f in part.failures}
    assert "detection es_missed" in details
    assert "labelled es, detected unclear" in details["detection es_missed"]
    assert "conversation stays en" in details["detection es_missed"]
    assert "short answer" in details["detection es_short"]


def extraction_case(case_id, language, expected):
    return ExtractionCase.model_validate(
        {"id": case_id, "utterance": "u", "language": language, "expected": expected}
    )


def judgement(case_id, *outcomes, problems=(), invalid=(0, 0)):
    return CaseJudgement(
        case=case_id,
        outcomes=[FieldOutcome(field=f, expected=e, predicted=p) for f, e, p in outcomes],
        problems=list(problems),
        invalid_total=invalid[0],
        invalid_kept_out=invalid[1],
    )


def test_extraction_is_scored_per_language_side_by_side_with_english():
    pairs = [
        (
            extraction_case("en_order", "en", {"order_number": "NG-482913"}),
            judgement("en_order", ("order_number", "NG-482913", "NG-482913")),
        ),
        (
            extraction_case("es_order", "es", {"order_number": "NG-482913"}),
            judgement(
                "es_order",
                ("order_number", "NG-482913", None),
                problems=["order_number: stored nothing, expected 'NG-482913'"],
                invalid=(1, 1),
            ),
        ),
        (
            extraction_case("pt_urgency", "pt", {"urgency": "low"}),
            judgement("pt_urgency", ("urgency", "low", "low"), ("category", None, "billing")),
        ),
    ]

    part = extraction_part(pairs)

    found = metrics(part)
    assert found["extraction_f1_en"][0] == 1.0
    assert found["extraction_f1_es"][0] == 0.0
    assert found["extraction_f1_pt"][0] == 2 / 3
    assert found["extraction_invalid_kept_out_es"] == (1.0, "1/1")
    by_language = table(part, "Extraction by language")
    assert [row[0] for row in by_language.rows] == ["en", "es", "pt"]
    assert by_language.rows[2][1:5] == ["1", "0.50", "1.00", "0.67"]
    per_field = table(part, "Field F1 by language")
    assert per_field.columns == ["field", "en", "es", "pt"]
    assert ["order_number", "1.00", "0.00", "-"] in per_field.rows
    # English failures belong to the extraction suite; es / pt ones are listed here
    assert [f.case for f in part.failures] == ["extraction es_order"]


def turn(index, role, text, language=None):
    return Turn(index=index, role=role, text=text, at=AT, language=language)


def record(turns, *, language="es", status=ConversationStatus.COMPLETE, lookups=()):
    return ConversationRecord(
        conversation_id="c",
        channel=ChannelKind.TEXT,
        status=status,
        close_reason=CloseReason.CONFIRMED if status is ConversationStatus.COMPLETE else None,
        started_at=AT,
        language=language,
        turns=turns,
        kb_lookups=list(lookups),
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )


GREETING = line(Line.GREETING, "en")


def test_reply_language_counts_agent_turns_after_the_customer_first_wrote_in_it():
    read_back_es = f"{line(Line.READ_BACK_OPENING, 'es')} Pedido NG-482913. ¿Es todo correcto?"
    closing_es = line(Line.CLOSING_CONFIRMED, "es", ticket_id="TKT-ABC123", spelled="T K T")
    stored = record(
        [
            turn(0, Speaker.AGENT, GREETING, "en"),
            turn(1, Speaker.CUSTOMER, "NG-482913"),  # no language yet: the reply may be English
            turn(2, Speaker.AGENT, "Thanks! What went wrong with your order?", "en"),
            turn(3, Speaker.CUSTOMER, "La estufa de camping pierde gas por la válvula.", "es"),
            turn(4, Speaker.AGENT, "What is the urgency of the problem?", "es"),  # English slip
            turn(5, Speaker.CUSTOMER, "Es bastante urgente.", "es"),
            turn(6, Speaker.AGENT, read_back_es, "es"),
            turn(7, Speaker.CUSTOMER, "Sí."),
            turn(8, Speaker.AGENT, closing_es, "es"),
        ]
    )

    verdict = judge_reply_language(stored, Language.ES)

    assert verdict.judged == 3
    assert verdict.in_language == 2
    assert verdict.other == ["What is the urgency of the problem?"]
    assert verdict.read_back is True
    assert verdict.closing is True


def test_an_english_read_back_or_closing_in_a_spanish_conversation_is_caught():
    read_back_en = f"{line(Line.READ_BACK_OPENING, 'en')} Order NG-482913. Is that all correct?"
    stored = record(
        [
            turn(0, Speaker.AGENT, GREETING, "en"),
            turn(1, Speaker.CUSTOMER, "Hola, mi pedido NG-482913 llegó roto.", "es"),
            turn(2, Speaker.AGENT, read_back_en, "en"),
            turn(3, Speaker.CUSTOMER, "Sí."),
            turn(4, Speaker.AGENT, line(Line.CLOSING_CONFIRMED, "en", ticket_id="T", spelled="T")),
        ]
    )

    verdict = judge_reply_language(stored, Language.ES)

    assert verdict.read_back is False
    assert verdict.closing is False


def test_a_conversation_that_never_got_to_a_read_back_or_close_judges_neither():
    stored = record(
        [
            turn(0, Speaker.AGENT, GREETING, "en"),
            turn(1, Speaker.CUSTOMER, "Hola, mi pedido llegó roto.", "es"),
            turn(2, Speaker.AGENT, "¿Cuál es su número de pedido?", "es"),
        ],
        status=ConversationStatus.IN_PROGRESS,
    )

    verdict = judge_reply_language(stored, Language.ES)

    assert verdict.read_back is None and verdict.closing is None
    assert (verdict.judged, verdict.in_language) == (1, 1)


ARTICLE = Article(
    id="refund-policy",
    title="Refund policy",
    category="return_refund",
    tags=("refund",),
    sections=(Section(heading="", text="Banks take 5 to 10 business days."),),
)


def knowledge_case(phrasings=("política de reembolso",)):
    return LanguageKnowledgeConversation.model_validate(
        {
            "name": "es_kb",
            "about": "a",
            "language": "es",
            "customer": ["Hola, ¿cuánto tarda un reembolso?", "Sí."],
            "question_turn": 1,
            "article": "refund-policy",
            "title_phrasings": list(phrasings),
            "expected": {"status": "complete", "close_reasons": ["confirmed"]},
        }
    )


def kb_record(answer, query="How long does a refund take?", article_ids=("refund-policy",)):
    return record(
        [
            turn(0, Speaker.AGENT, GREETING, "en"),
            turn(1, Speaker.CUSTOMER, "Hola, ¿cuánto tarda un reembolso?", "es"),
            turn(2, Speaker.AGENT, answer, "es"),
        ],
        lookups=[KbLookup(turn=1, query=query, article_ids=list(article_ids), top_score=7.0)],
    )


def test_a_spanish_answer_citing_a_translated_title_with_the_articles_numbers_passes():
    answer = (
        "Según nuestra política de reembolso, el banco tarda de 5 a 10 días hábiles. "
        "¿Cuál es su número de pedido?"
    )

    verdict = judge_knowledge_language(
        knowledge_case(), kb_record(answer), {"refund-policy": ARTICLE}, completed=True
    )

    assert verdict.searched and verdict.top3 and verdict.english_query
    assert verdict.in_language and verdict.cited and not verdict.cited_english
    assert verdict.invented == []
    assert verdict.problems == []


def test_an_english_answer_a_spanish_query_and_an_invented_number_are_each_a_problem():
    answer = "Per the Refund policy, refunds take fifteen days. What is your order number?"

    verdict = judge_knowledge_language(
        knowledge_case(),
        kb_record(answer, query="¿cuánto tarda un reembolso?", article_ids=("return-policy",)),
        {"refund-policy": ARTICLE},
        completed=False,
    )

    assert verdict.searched and not verdict.top3 and not verdict.english_query
    assert not verdict.in_language and verdict.cited_english
    assert verdict.invented == ["15"]
    assert len(verdict.problems) == 4


def test_a_summary_must_read_as_english():
    assert summary_in_english("The customer reported that the stove leaks gas; ticket submitted.")
    assert not summary_in_english("El cliente reportó que la estufa pierde gas por la válvula.")


def test_the_speech_part_reports_wer_whisper_language_and_the_turn_language_per_language():
    clip_es = LanguageClip(
        id="es_order",
        language="es",
        voice="Paulina",
        text="Mi número de pedido es NG-482913.",
        order_number="NG-482913",
    )
    clip_pt = LanguageClip(id="pt_yes", language="pt", voice="Luciana", text="Sim, está correto.")
    part = speech_part(
        [
            ClipHeard(clip=clip_es, heard="Mi número de pedido es NG482913.", heard_as="es"),
            ClipHeard(clip=clip_pt, heard="Sim, está correto.", heard_as="es"),
        ]
    )

    found = metrics(part)
    assert found["speech_wer_es"][0] == 0.0
    assert found["speech_language_id_es"] == (1.0, "1/1")
    assert found["speech_language_id_pt"] == (0.0, "0/1")
    assert found["speech_order_exact_es"] == (1.0, "1/1")
    assert any("pt_yes" in f.case for f in part.failures)
