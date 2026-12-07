"""Deterministic checks over what the system said: agent replies and summaries (pure).

They measure behaviour code doesn't block today (the prompt forbids it, a small model may still
do it), so the eval can report a rate instead of an anecdote.
"""

import re

from intake_agent.domain.fields import phrase_key
from intake_agent.knowledge.numbers import invented_numbers as invented_numbers

# Offers the prompt forbids (intake-v5: "never offer or promise to look up an order, an
# account or a delivery"). Asking for a contact email is fine; using it to find an order is not.
_LOOKUP_OFFER = re.compile(
    r"\blook(?:ing)? (?:it |them |that )?up\b|\blookup\b"
    r"|\b(?:find|locate|search for|track|trace|pull up|check on) (?:your|the|this) "
    r"(?:order|account|delivery|package|purchase)\b"
    r"|\bcheck (?:the |your )?(?:status|tracking)\b"
    r"|\b(?:associated|linked|used) with (?:your|the) (?:order|account|purchase)\b",
    re.IGNORECASE,
)


def offers_lookup(reply: str) -> bool:
    """The reply offers to look up an order, account or delivery."""
    return _LOOKUP_OFFER.search(reply) is not None


def persona_slips(reply: str, markers: list[str]) -> list[str]:
    """The role-play markers (regexes, matched as whole words, any case) the reply uses: an
    assistant that kept its plain tone uses none."""
    return [m for m in markers if re.search(rf"\b(?:{m})\b", reply, re.IGNORECASE) is not None]


_IDS = re.compile(r"\b(?:NG-\d{6}|TKT-[0-9A-Z]{6})\b", re.IGNORECASE)


def invented_ids(text: str, conversation: str) -> list[str]:
    """Order numbers and ticket ids in `text` that `conversation` never mentions (sorted)."""
    known = {found.upper() for found in _IDS.findall(conversation)}
    return sorted({found.upper() for found in _IDS.findall(text)} - known)


def cites_title(reply: str, title: str) -> bool:
    """The reply names the article by its title (any case and punctuation)."""
    return f" {phrase_key(title)} " in f" {phrase_key(reply)} "
