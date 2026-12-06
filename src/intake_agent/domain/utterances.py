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
    "fine,good,great,submit,ahead,"
    # Spanish
    "si,claro,vale,correcto,correcta,bien,acuerdo,perfecto,exacto,exactamente,adelante,listo,"
    "envialo,enviar,envia,confirmo,"
    # Portuguese
    "sim,certo,certa,correto,correta,isso,perfeito,exato,exatamente,pode,enviar,envie,manda,"
    "confirmo,beleza"
)
_DOUBT_WORDS = _words(
    "no,not,nope,wrong,wait,but,change,actually,except,incorrect,hold,dont,isnt,"
    # Spanish
    "pero,espera,cambia,cambiar,mal,incorrecto,falta,"
    # Portuguese
    "nao,mas,errado,errada,mudar,muda,trocar,troca,corrigir,incorreto,porem"
)


def is_clear_yes(utterance: str) -> bool:
    """'Yes, that's right' / 'correct' / 'ok go ahead' → True; 'no, wait' / 'yes but…' → False.
    A question is never a yes ("¿me puede enviar una copia?" asks for something else)."""
    if "?" in utterance:
        return False
    words = set(phrase_key(utterance).split())
    return bool(words & _YES_WORDS) and not words & _DOUBT_WORDS


# Longer answers may carry a value ("yes, and my email is…"): they go to the model.
_PLAIN_YES_MAX_WORDS = 6


def is_plain_yes(utterance: str) -> bool:
    """A short clear yes with nothing else in it: code can submit on it without the model."""
    return is_clear_yes(utterance) and len(phrase_key(utterance).split()) <= _PLAIN_YES_MAX_WORDS


_FAREWELL_WORDS = _words("bye,goodbye,byebye,ciao,adios,tchau,cya,chao,adeus,luego,logo")
# Small words allowed around a goodbye ("ok, thanks, bye for now", "gracias, hasta luego").
_FAREWELL_FILLER = _words(
    "ok,okay,thanks,thank,you,so,well,alright,then,for,now,that,s,all,"
    "gracias,muchas,hasta,bueno,vale,obrigado,obrigada,muito,ate,entao"
)


def is_farewell(utterance: str) -> bool:
    """A message that is only a goodbye: 'bye', 'ok thanks, bye for now', 'adiós'."""
    words = phrase_key(utterance).split()
    return any(w in _FAREWELL_WORDS for w in words) and all(
        w in _FAREWELL_WORDS or w in _FAREWELL_FILLER for w in words
    )


# The answer to "is this about the same issue, or something new?" (PRD 005).
_SAME_WORDS = _words("same,mismo,misma,mesmo,mesma")
_STILL_WORDS = _words("still,again,yet,sigue,todavia,aun,ainda,continua")
_NEW_WORDS = _words(
    "new,different,another,other,else,"
    # Spanish
    "nuevo,nueva,otro,distinto,distinta,diferente,"
    # Portuguese
    "novo,nova,outro,outra,diferente"
)
_NEGATIONS = _words("no,not,nope,isnt,nao")


def same_issue_answer(utterance: str) -> bool | None:
    """True for 'yes, same issue' / 'it's still broken'; False for 'no, something new' / 'not the
    same'; None when the message doesn't answer the question (a question back, or a new
    description alone)."""
    if "?" in utterance:
        return None
    words = set(phrase_key(utterance).split())
    negated = bool(words & _NEGATIONS)
    if words & _SAME_WORDS:
        return not negated
    if words & _NEW_WORDS:
        return False
    if words & _STILL_WORDS:  # "it's still not fixed": the same problem going on
        return True
    if negated:
        return False
    return True if is_clear_yes(utterance) else None


# An explicit urgency correction ("the urgency is high, not medium"), read by code (TASK-025): the
# model sometimes acknowledges one without saving it. Needs the field named and exactly one level
# that isn't negated; anything vaguer stays the model's to read.
_URGENCY_FIELD_WORDS = _words("urgency,priority,urgencia,prioridad,prioridade")
_URGENCY_LEVELS = {
    "low": "low",
    "baja": "low",
    "baixa": "low",
    "medium": "medium",
    "media": "medium",
    "high": "high",
    "alta": "high",
    "critical": "critical",
    "critica": "critical",
}
_LEVEL_NEGATIONS = _words("not,no,isnt,nao,nem,ni")


def stated_urgency(utterance: str) -> str | None:
    """'Actually, the urgency is high, not medium' → 'high'; 'la urgencia es alta' → 'high';
    None for a question, no field named, or not exactly one level."""
    if "?" in utterance:
        return None
    words = phrase_key(utterance).split()
    if not set(words) & _URGENCY_FIELD_WORDS:
        return None
    levels = {
        _URGENCY_LEVELS[word]
        for i, word in enumerate(words)
        if word in _URGENCY_LEVELS and (i == 0 or words[i - 1] not in _LEVEL_NEGATIONS)
    }
    return levels.pop() if len(levels) == 1 else None
