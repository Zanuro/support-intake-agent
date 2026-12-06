"""Deterministic reading of a few customer intents that code must not leave to the model.

A clear yes gates `submit_ticket`; a plain goodbye closes the conversation without a model call.
Word lists include a few Spanish/Portuguese words (accents are stripped first). Pure code.
"""

from intake_agent.domain.fields import phrase_key


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split(","))


# A yes needs one of these words and none of the doubt words.
_YES_WORDS = _words(
    "yes,yeah,yep,yup,correct,right,ok,okay,sure,confirm,confirmed,perfect,exactly,absolutely,"
    "fine,good,great,submit,ahead,si,sim,claro,vale,correcto,certo"
)
_DOUBT_WORDS = _words(
    "no,not,nope,wrong,wait,but,change,actually,except,incorrect,hold,dont,isnt,nao"
)


def is_clear_yes(utterance: str) -> bool:
    """'Yes, that's right' / 'correct' / 'ok go ahead' → True; 'no, wait' / 'yes but…' → False."""
    words = set(phrase_key(utterance).split())
    return bool(words & _YES_WORDS) and not words & _DOUBT_WORDS


# Longer answers may carry a value ("yes, and my email is…"): they go to the model.
_PLAIN_YES_MAX_WORDS = 6


def is_plain_yes(utterance: str) -> bool:
    """A short clear yes with nothing else in it: code can submit on it without the model."""
    return is_clear_yes(utterance) and len(phrase_key(utterance).split()) <= _PLAIN_YES_MAX_WORDS


_FAREWELL_WORDS = _words("bye,goodbye,byebye,ciao,adios,tchau,cya")
# Small words allowed around a goodbye ("ok, thanks, bye for now").
_FAREWELL_FILLER = _words(
    "ok,okay,thanks,thank,you,so,well,alright,then,for,now,that,s,all,gracias,obrigado,obrigada"
)


def is_farewell(utterance: str) -> bool:
    """A message that is only a goodbye: 'bye', 'ok thanks, bye for now', 'adiós'."""
    words = phrase_key(utterance).split()
    return any(w in _FAREWELL_WORDS for w in words) and all(
        w in _FAREWELL_WORDS or w in _FAREWELL_FILLER for w in words
    )
