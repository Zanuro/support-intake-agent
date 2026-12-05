"""Ticket ids are short and speakable: read back to the customer, maybe over the phone."""

import random
import re

from intake_agent.clock import SpeakableTicketIds

AMBIGUOUS = set("0O1IL")


def test_ticket_ids_are_short_speakable_and_free_of_ambiguous_characters():
    ids = SpeakableTicketIds(random.Random(7))

    generated = [ids.new_id() for _ in range(500)]

    assert all(re.fullmatch(r"TKT-[A-Z0-9]{6}", i) for i in generated)
    assert not AMBIGUOUS & set("".join(i.removeprefix("TKT-") for i in generated))
    assert len(set(generated)) == len(generated)


# Spelled out by the voice, these come back from speech recognition as words or as each other:
# A → "a", C → "see", E → "A", N → "and", 4 → "for", W ("double-u") dropped. Measured TASK-009:
# 56/60 TTS→STT round trips exact with them, 60/60 without.
HEARD_AS_WORDS = set("ACENW4")


def test_ticket_ids_leave_out_characters_speech_recognition_hears_as_words():
    ids = SpeakableTicketIds(random.Random(7))

    used = set("".join(ids.new_id().removeprefix("TKT-") for _ in range(500)))

    assert not HEARD_AS_WORDS & used


def test_the_same_seed_gives_the_same_ids():
    first = SpeakableTicketIds(random.Random(7))
    second = SpeakableTicketIds(random.Random(7))

    assert [first.new_id() for _ in range(3)] == [second.new_id() for _ in range(3)]
