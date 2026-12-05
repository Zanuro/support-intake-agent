"""Spoken form of a reply (pure): what the voice says, while the screen shows the text as is.

Kokoro reads "NG-482913" as a number ("NG four hundred eighty-two thousand…"), so ids are spelled
out one character at a time: "N G, 4 8 2 9 1 3".
"""

import re

# An id: capital-letter prefix, a hyphen, then capitals/digits (NG-482913).
_ID = re.compile(r"\b([A-Z]{2,4})-([A-Z0-9]{4,8})\b")


def speakable(text: str) -> str:
    """The reply as the voice should say it: ids spelled out, everything else as written."""
    return _ID.sub(_spell, text)


def _spell(match: re.Match[str]) -> str:
    return ", ".join(" ".join(part) for part in match.groups())
