"""What the voice says: ids and email addresses spelled out, so the customer can check them."""

from intake_agent.channels.spoken import sentences, speakable


def test_an_order_number_is_spelled_out_character_by_character():
    spoken = speakable("Let me read your ticket back. Order NG-482913.")

    assert spoken == "Let me read your ticket back. Order N G, 4 8 2 9 1 3."


def test_a_ticket_id_with_letters_and_digits_is_spelled_out():
    spoken = speakable("Your ticket number is TKT-7K4Q2M.")

    assert spoken == "Your ticket number is T K T, 7 K 4 Q 2 M."


def test_other_text_is_said_as_written():
    text = "Is that all correct? Say yes, or tell me what to change."

    assert speakable(text) == text


def test_an_email_is_spelled_out_with_its_symbols_said_as_words():
    """TASK-032: said as written, Whisper heard 0/2 emails back; spelled, a mishearing shows up in
    the read-back. The top-level domain is said as a word ("com"), the rest letter by letter."""
    spoken = speakable("Email: dana.whitfield@example.com. Is that all correct?")

    assert spoken == (
        "Email: D, A, N, A; dot; W, H, I, T, F, I, E, L, D; at; E, X, A, M, P, L, E; dot; com. "
        "Is that all correct?"
    )


def test_underscores_dashes_and_digits_in_an_email_are_said_too():
    assert speakable("maria_lo-2@mail.org") == (
        "M, A, R, I, A; underscore; L, O; dash; 2; at; M, A, I, L; dot; org"
    )


def test_an_email_is_spelled_with_the_symbol_words_of_the_conversation_language():
    assert speakable("Correo: ana_b@correo.es.", "es") == (
        "Correo: A, N, A; guion bajo; B; arroba; C, O, R, R, E, O; punto; es."
    )
    assert speakable("E-mail: ana-b@mail.com.br.", "pt") == (
        "E-mail: A, N, A; hífen; B; arroba; M, A, I, L; ponto; C, O, M; ponto; br."
    )


def test_a_reply_is_split_into_sentences_so_the_first_can_play_while_the_rest_is_made():
    assert sentences("Thanks, noted. What went wrong? Tell me!  ") == [
        "Thanks, noted.",
        "What went wrong?",
        "Tell me!",
    ]


def test_spelled_ids_and_emails_stay_in_their_sentence():
    spoken = speakable("Order NG-482913. Email: ana@mail.com. Is that all correct?")

    assert sentences(spoken) == [
        "Order N G, 4 8 2 9 1 3.",
        "Email: A, N, A; at; M, A, I, L; dot; com.",
        "Is that all correct?",
    ]


def test_spanish_questions_and_text_without_a_full_stop_are_sentences_too():
    assert sentences("Gracias. ¿Qué tan urgente es?") == ["Gracias.", "¿Qué tan urgente es?"]
    assert sentences("ok") == ["ok"]
    assert sentences("   ") == []
