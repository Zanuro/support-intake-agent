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


def test_the_same_seed_gives_the_same_ids():
    first = SpeakableTicketIds(random.Random(7))
    second = SpeakableTicketIds(random.Random(7))

    assert [first.new_id() for _ in range(3)] == [second.new_id() for _ in range(3)]
