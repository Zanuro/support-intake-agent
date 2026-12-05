"""What the voice says: ids spelled out so the customer can hear and write them down."""

from intake_agent.channels.spoken import speakable


def test_an_order_number_is_spelled_out_character_by_character():
    spoken = speakable("Let me read your ticket back. Order NG-482913.")

    assert spoken == "Let me read your ticket back. Order N G, 4 8 2 9 1 3."


def test_a_ticket_id_with_letters_and_digits_is_spelled_out():
    spoken = speakable("Your ticket number is TKT-7K4Q2M.")

    assert spoken == "Your ticket number is T K T, 7 K 4 Q 2 M."


def test_other_text_is_said_as_written():
    text = "Email: jane.doe@example.com. Is that all correct? Say yes, or tell me what to change."

    assert speakable(text) == text  # Kokoro already says "at" (spelling it out heard worse)
