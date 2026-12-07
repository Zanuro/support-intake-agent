"""Eval metrics are pure functions checked on tiny hand-computed cases."""

from intake_agent.evals.metrics import (
    FieldOutcome,
    email_in,
    field_scores,
    heard_back,
    key_point_coverage,
    micro_average,
    order_digits_heard,
    order_number_in,
    percentile,
    word_error_rate,
)


def test_field_scores_count_a_wrong_value_as_a_false_positive_and_a_false_negative():
    outcomes = [
        FieldOutcome(field="order_number", expected="NG-111111", predicted="NG-111111"),  # tp
        FieldOutcome(field="order_number", expected="NG-222222", predicted=None),  # fn
        FieldOutcome(field="order_number", expected=None, predicted="NG-333333"),  # fp
        FieldOutcome(field="order_number", expected="NG-444444", predicted="NG-555555"),  # fp+fn
        FieldOutcome(field="category", expected="damaged_item", predicted="damaged_item"),
        FieldOutcome(field="category", expected=None, predicted=None),  # nothing to count
    ]

    scores = {s.field: s for s in field_scores(outcomes)}

    order = scores["order_number"]
    assert (order.tp, order.fp, order.fn) == (1, 2, 2)
    assert order.precision == order.recall == order.f1 == 1 / 3
    category = scores["category"]
    assert (category.precision, category.recall, category.f1) == (1.0, 1.0, 1.0)


def test_the_micro_average_pools_the_counts_of_every_field():
    scores = field_scores(
        [
            FieldOutcome(field="order_number", expected="NG-111111", predicted="NG-111111"),
            FieldOutcome(field="urgency", expected="high", predicted="critical"),
            FieldOutcome(field="urgency", expected="low", predicted="low"),
        ]
    )

    pooled = micro_average(scores)

    assert (pooled.field, pooled.tp, pooled.fp, pooled.fn) == ("all fields", 2, 1, 1)
    assert pooled.f1 == 2 / 3


def test_word_error_rate_is_edits_over_reference_words_ignoring_case_and_punctuation():
    # one substitution (pole → hole) and one insertion (today) over 4 reference words
    assert word_error_rate("The tent pole broke.", "the tent hole broke, today") == 0.5
    assert word_error_rate("My order arrived", "my order arrived") == 0.0
    assert word_error_rate("one two", "") == 1.0  # both words deleted


def test_an_id_counts_as_one_word_however_it_is_spelled_or_punctuated():
    reference = "My order number is NG-482913."
    for heard in ("My order number is N G 4 8 2 9 1 3", "my order number is NG482,913"):
        assert word_error_rate(reference, heard) == 0.0, heard
    assert word_error_rate(reference, "My order number is NG-482918") == 0.2


def test_the_order_number_is_found_in_a_transcript_however_it_was_heard():
    assert order_number_in("My order number is NG482,913.") == "NG-482913"
    assert order_number_in("Order N G 2 6 4 8 1 0, the zipper broke.") == "NG-264810"
    assert order_number_in("it's n g five five nine two zero four") == "NG-559204"
    assert order_number_in("Mi pedido es el NG 731942 y llegó tarde") == "NG-731942"
    assert order_number_in("I don't have the order number") is None


def test_percentiles_interpolate_between_the_closest_measurements():
    timings = [400, 100, 300, 200]

    assert percentile(timings, 50) == 250
    assert percentile(timings, 95) == 385  # rank 0.95 * 3 = 2.85 → 300 + 0.85 * 100
    assert percentile([7], 95) == 7
    assert percentile([], 50) is None


def test_key_point_coverage_counts_points_said_in_any_of_their_accepted_phrasings():
    points = [
        ["NG-731942"],
        ["damaged item", "damaged"],
        ["high urgency", "urgent"],
        ["TKT-7K4Q2M"],
    ]
    text = "Order NG 731942 arrived Damaged; the customer marked it high priority."

    coverage = key_point_coverage(points, text)

    assert coverage.found == ["NG-731942", "damaged item"]
    assert coverage.missed == ["high urgency", "TKT-7K4Q2M"]
    assert coverage.rate == 0.5


def test_a_phrase_matches_whole_words_only():
    assert key_point_coverage([["low"]], "The customer will follow up").missed == ["low"]


def test_an_email_is_found_in_a_transcript_written_or_spoken():
    assert email_in("Email: Dana.Whitfield@example.com.") == "dana.whitfield@example.com"
    assert email_in("it's ana dot silva at example dot com") == "ana.silva@example.com"
    assert email_in("ana.silva at example.com") == "ana.silva@example.com"
    assert email_in("no email here") is None


def test_a_spelled_email_is_found_the_way_the_domain_reads_it():
    """The round trip counts what the email normaliser would accept (TASK-032)."""
    heard = "Email: D-A-N-A dot W-H-I-T-F-I-E-L-D at example dot com. Is that all correct?"
    assert email_in(heard) == "dana.whitfield@example.com"


def test_a_critical_value_is_heard_back_when_its_transcript_holds_it_exactly():
    assert heard_back("ticket_id", "TKT-7K3Q2M", "Your ticket number is TKT, 7K3Q2M.")
    assert not heard_back("ticket_id", "TKT-7K3Q2M", "Your ticket number is TKT 7K for Q2M.")
    assert heard_back("order_number", "NG-482913", "Order N G, 4 8 2 9 1 3.")
    assert heard_back("email", "ana.silva@example.com", "Email ana.silva at example.com")


def test_a_hyphen_inside_a_heard_id_does_not_split_it():
    assert heard_back("ticket_id", "TKT-7K3Q2M", "Your ticket number is TKT, 7K3-Q2M.")


def test_order_digits_count_as_heard_when_the_six_digits_come_through_whatever_the_prefix():
    assert order_digits_heard("NG-559204", "Meu pedido é MG559204, e a mochila chegou quebrada.")
    assert order_digits_heard("NG-482913", "my order is n g four eight two nine one three")
    assert not order_digits_heard("NG-731942", "Mi número de pedidos en SG-73942")
