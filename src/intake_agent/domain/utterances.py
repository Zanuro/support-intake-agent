"""Deterministic reading of a few customer intents that code must not leave to the model.

A clear yes gates `submit_ticket`; a plain goodbye closes the conversation without a model call.
Word lists include a few Spanish/Portuguese words (accents are stripped first). Pure code.
"""

import re
from collections.abc import Callable

from intake_agent.domain.fields import (
    ARTICLES,
    FieldName,
    InvalidFieldValueError,
    category_mentions,
    emails_in,
    normalise_contact_email,
    phrase_key,
    prefixed_orders,
    without_unrelated_questions,
)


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
    "confirmo,beleza,"
    # TASK-050
    "dale"
)
# Yes phrases whose words alone are not a yes ("así que…" is not "así es").
_YES_PHRASES = ("asi es", "eso es", "e isso")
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
    key = phrase_key(utterance)
    words = set(key.split())
    said_yes = bool(words & _YES_WORDS) or any(
        f" {phrase} " in f" {key} " for phrase in _YES_PHRASES
    )
    return said_yes and not words & _DOUBT_WORDS


# Longer answers may carry a value ("yes, and my email is…"): they go to the model.
_PLAIN_YES_MAX_WORDS = 6


def is_plain_yes(utterance: str) -> bool:
    """A short clear yes with nothing else in it: code can submit on it without the model."""
    return is_clear_yes(utterance) and len(phrase_key(utterance).split()) <= _PLAIN_YES_MAX_WORDS


# A bare no to the read-back, with no correction in it (TASK-074): code asks what to change.
_PLAIN_NO = _words(
    "no,nope,nah,no no,not quite,not really,wrong,thats wrong,thats not right,not right,"
    "incorrect,no thats wrong,no thats not right,no its not,no es correcto,no esta bien,"
    "incorrecto,esta mal,no no es,nao,nao esta certo,nao e isso,errado,incorreto,esta errado"
)


def is_plain_no(utterance: str) -> bool:
    return phrase_key(utterance) in _PLAIN_NO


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


_RESUME_VERBS = _words("continue,resume,continuar,retomar,retome,continuemos")
_RESUME_FILLER = _words(
    "the,this,it,is,its,issue,case,ticket,problem,please,el,la,o,problema,por,favor"
)


def resume_consent_only(utterance: str) -> bool:
    words = set(phrase_key(utterance).split())
    return bool(words) and words <= (_YES_WORDS | _SAME_WORDS | _RESUME_VERBS | _RESUME_FILLER)


# Words that may stand between a negation and "same": "not the same", "no es el mismo",
# "não é o mesmo", "isn't really the same".
_BETWEEN_NOT_AND_SAME = _words("the,is,its,it,really,exactly,es,el,la,lo,e,o,a,um,uma,un,una")


def _negates_same(tokens: list[str]) -> bool:
    for i, token in enumerate(tokens):
        if token not in _SAME_WORDS:
            continue
        j = i - 1
        while j >= 0 and tokens[j] in _BETWEEN_NOT_AND_SAME:
            j -= 1
        if j >= 0 and tokens[j] in _NEGATIONS:
            return True
    return False


def same_issue_answer(utterance: str) -> bool | None:
    """True for 'yes, same issue' / 'it's still broken'; False for 'no, something new' / 'not the
    same'; None when the message doesn't answer the question (a question back, or a new
    description alone)."""
    if "?" in utterance:
        return None
    tokens = phrase_key(utterance).split()
    words = set(tokens)
    negated = bool(words & _NEGATIONS)
    if words & _SAME_WORDS:
        # Only a negation of "same" itself ("not the same", "no es el mismo") makes it new: in
        # "same issue, still not fixed" the "not" is about the repair (TASK-061).
        return not _negates_same(tokens)
    if words & _RESUME_VERBS:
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
    if not set(words) & _URGENCY_FIELD_WORDS and not re.search(
        r"\b(?:keep|make) it (?:low|medium|high|critical)\b", phrase_key(utterance)
    ):
        return None
    levels = {
        _URGENCY_LEVELS[word]
        for i, word in enumerate(words)
        if word in _URGENCY_LEVELS and (i == 0 or words[i - 1] not in _LEVEL_NEGATIONS)
    }
    return levels.pop() if len(levels) == 1 else None


# An explicit category correction ("the category is a wrong item, not a damaged item"), read by code
# (TASK-031) like the urgency one: the field named and exactly one category phrase from the synonym
# table that isn't negated.
_CATEGORY_FIELD_PHRASES = (
    "category",
    "kind of problem",
    "type of problem",
    "categoria",
    "tipo de problema",
)


def _negated(words: list[str], start: int) -> bool:
    """The word before `start`, skipping articles ("not a damaged item"), is a negation."""
    i = start - 1
    while i >= 0 and words[i] in ARTICLES:
        i -= 1
    return i >= 0 and words[i] in _LEVEL_NEGATIONS


def stated_category(utterance: str) -> str | None:
    """'The category is a wrong item, not a damaged item' → 'wrong_item'; 'la categoría es
    artículo equivocado' → 'wrong_item'; None for a question, no field named, or not exactly one
    category."""
    if "?" in utterance:
        return None
    key = phrase_key(utterance)
    words = key.split()
    hits = category_mentions(key)
    negated = [(start, end) for start, end, _ in hits if _negated(words, start)]
    if not negated and not any(f" {p} " in f" {key} " for p in _CATEGORY_FIELD_PHRASES):
        return None
    categories = {
        category.value
        for start, end, category in hits
        if not any(n_start <= start and end <= n_end for n_start, n_end in negated)
    }
    return categories.pop() if len(categories) == 1 else None


def arrival_category(utterance: str) -> str | None:
    """An explicit condition on arrival, such as 'chegou quebrada' or 'llegó rota'."""
    if "?" in utterance:
        return None
    key = phrase_key(utterance)
    if re.search(r"\b(?:no|nao|nunca) (?:chegou|llego)\b", key):
        return None
    match = re.search(r"\b(?:chegou|llego) ([a-z]+)\b", key)
    if match is None:
        return None
    categories = {c.value for _, _, c in category_mentions(match[1])}
    return categories.pop() if len(categories) == 1 else None


def declared_category(text: str) -> str | None:
    """A direct classification such as "es un producto equivocado" before the read-back."""
    if "?" in text or "¿" in text:
        return None
    categories = set()
    for clause in re.split(r"[.,;!]", text):
        match = re.fullmatch(r"(?:es|e) (?:un|una|um|uma) (.+)", phrase_key(clause))
        if match:
            categories.update(
                category
                for start, end, category in category_mentions(match[1])
                if start == 0 and end == len(match[1].split())
            )
    return categories.pop().value if len(categories) == 1 else None


def described_damage(utterance: str) -> bool:
    """A customer describes a product part breaking, in Spanish or Portuguese."""
    if "?" in utterance or "¿" in utterance:
        return False
    for clause in re.split(r"[.,;!]", utterance):
        key = phrase_key(clause)
        if re.match(
            r"^(?:(?:a|o|la|el|minha|meu|mi) )?(?:fivela|hebilla|ziper|cremallera|alca|correa)"
            r"(?: (?:da|do|de la|del) [a-z]+)? (?:quebrou|arrebentou|se rompio)\b",
            key,
        ):
            return True
    return False


def stated_email(utterance: str) -> str | None:
    """'Yes, and my email is dana@example.com' → 'dana@example.com'; None for a question, or not
    exactly one whole typed address (TASK-031)."""
    if "?" in utterance:
        return None
    found = emails_in(utterance)
    if not found and (
        intro := re.search(
            r"\b(?:my (?:e-?mail|email address) is|mi (?:correo|e-?mail) es|meu e-?mail [eé])\s+",
            utterance,
            re.I,
        )
    ):
        try:
            return normalise_contact_email(utterance[intro.end() :].strip())
        except InvalidFieldValueError:
            return None
    return found.pop() if len(found) == 1 else None


_NAME_INTRO = re.compile(r"\b(?:my name is|me llamo|meu nome [eé]|mi nombre es|me chamo)\s+", re.I)
_NAME = re.compile(r"[^\W\d_]+(?:[\u2019'-][^\W\d_]+)*(?: [^\W\d_]+(?:[\u2019'-][^\W\d_]+)*){0,3}")


def repair_spoken_order(text: str, language: str | None) -> str:
    """Repair known es/pt recogniser prefix slips only when all six digits are present."""
    if language not in {"es", "pt"}:
        return text
    return re.sub(r"\b(?:mg|g)[ -]?(\d{6})\b", r"NG-\1", text, flags=re.I)


def stated_order(utterance: str) -> str | None:
    orders = prefixed_orders(utterance)
    return orders.pop() if len(orders) == 1 and "?" not in utterance else None


def stated_name(utterance: str) -> str | None:
    parts = _NAME_INTRO.split(utterance)
    if len(parts) != 2 or "?" in utterance:
        return None
    candidate = re.split(
        r"[,.;:!?]|\s+(?:and|y|e|my order|for order)\s+", parts[1], maxsplit=1, flags=re.I
    )[0].strip()
    return candidate if _NAME.fullmatch(candidate) else None


# Values a customer can state explicitly enough for code to save them when the model doesn't.
_STATED_READERS: tuple[tuple[FieldName, Callable[[str], str | None]], ...] = (
    (FieldName.ORDER_NUMBER, stated_order),
    (FieldName.CUSTOMER_NAME, stated_name),
    (FieldName.CATEGORY, stated_category),
    (FieldName.URGENCY, stated_urgency),
    (FieldName.CONTACT_EMAIL, stated_email),
)


def stated_values(utterance: str) -> dict[FieldName, str]:
    """Every value the message states explicitly (field named, one value), by field."""
    stated = {field: read(utterance) for field, read in _STATED_READERS}
    return {field: value for field, value in stated.items() if value is not None}


# A question about the intake itself: the urgency or category options, what was recorded, or why
# a detail is needed ("¿qué opción de urgencia?", "qual categoria você registrou?"). The model
# answers it from the ticket state; it is not a shop-policy question needing the knowledge base
# (TASK-050).
_INTAKE_QUESTION = re.compile(
    r"\b(?:urgency|urgencia|urgencias|priority|prioridad|prioridade|category|categoria|"
    r"categorias|categories|opcion|opciones|option|options|opcao|opcoes|kind of problem|"
    r"tipo de problema|type of problem)\b"
    r"|\b(?:registr\w*|record(?:ed)?|anot\w*|pus\w*|put|wrote|escrib\w*|escrev\w*)\b"
    # "why do you need my order number?", "¿para qué necesita…?", "por que você precisa…?"
    r"|\b(?:why do you need|para que necesit\w*|por que necesit\w*|"
    r"(?:para|por) que (?:voce )?precis\w*)\b"
    # "what do you need from me?", "¿qué necesita?", "o que você precisa?" (TASK-074)
    # Not "¿qué necesito para devolverlo?": that one asks about the shop.
    r"|\b(?:what (?:do you|else do you|information do you) need|"
    r"que (?:mas )?(?:necesita|necesitas|necesitan)|"
    r"o que (?:mais )?(?:voce |vc )?(?:precisa|precisam))\b"
)


def asks_about_intake(utterance: str) -> bool:
    """True for a question about the ticket's own fields or what was recorded."""
    if "?" not in utterance and "¿" not in utterance:
        return False
    return _INTAKE_QUESTION.search(phrase_key(utterance)) is not None


# A social question that asks nothing about the shop or the order (TASK-051): "¿qué tal?", "how
# are you?", "are you a bot?", "what's the weather like?". The question has to be the whole
# clause, so "¿cómo está mi pedido?" and "¿qué tal la garantía?" stay questions for the agent.
_SMALL_TALK = re.compile(
    r"(?:(?:hi|hello|hey|hola|oi|ola) )?(?:"
    r"how are you(?: doing)?|hows it going|how is it going|hows your day|how is your day|"
    r"whats up|who are you|whats your name|what is your name|"
    r"are you (?:a |an )?(?:bot|robot|human|real person|real|ai)|"
    r"(?:whats|what is|hows|how is) the weather(?: like)?|will it rain|"
    r"que tal(?: esta| estas)?|como estas|como esta usted|como te va|como le va|quien eres|"
    r"como te llamas|eres (?:un |una )?(?:bot|robot|humano|persona real|ia)|"
    r"es usted (?:un |una )?(?:bot|robot|humano|persona real)|que tiempo hace|"
    r"como esta el (?:tiempo|clima)|va a llover|"
    r"tudo bem|tudo bom|como vai(?: voce)?|como (?:voce esta|esta voce)|quem e voce|"
    r"qual (?:e )?o seu nome|voce e (?:um |uma )?(?:robo|bot|humano|pessoa real|ia)|"
    r"como esta o tempo|vai chover"
    r")(?: (?:today|tomorrow|tonight|this weekend|there|hoy|manana|este fin de semana|alli|"
    r"hoje|amanha|neste fim de semana|ai))?"
    r"(?: (?:in|en|em) [a-z]+(?: [a-z]+)?)?"  # "…in Denver", "…en Madrid", "…em Lisboa"
)


def asks_small_talk(utterance: str) -> bool:
    """True when the message's question is small talk and the message names no order or
    category ("How are you? My order NG-123456 arrived broken." is about the ticket)."""
    if "?" not in utterance or prefixed_orders(utterance):
        return False
    # The question is the last clause: after the last "¿", or after the last sentence break.
    asked = re.split(r"[¿.!,;:]", utterance.rsplit("?", 1)[0])[-1]
    rest = utterance.replace(asked, " ")
    return _SMALL_TALK.fullmatch(phrase_key(asked)) is not None and not category_mentions(
        phrase_key(rest)
    )


# An explicit correction of the order number given in passing ("perdón, el pedido correcto es…",
# "sorry, wrong number, it's…", "na verdade o pedido certo é…"; TASK-050).
_ORDER_CORRECTION = re.compile(
    r"\b(?:actually|sorry|i meant|wrong (?:order|number)|correct (?:order|number|one) is|"
    r"perdon|me equivoque|en realidad|(?:pedido|numero) correcto|"
    r"desculp\w*|na verdade|errei|(?:pedido|numero) certo)\b"
)


def corrects_order(utterance: str) -> bool:
    return _ORDER_CORRECTION.search(phrase_key(utterance)) is not None


# "I don't know", "you decide": no answer to interpret (TASK-056). Matched inside the message.
_DEFERRALS = (
    "i dont know",
    "idk",
    "dunno",
    "you decide",
    "you choose",
    "up to you",
    "whatever",
    "doesnt matter",
    "dont mind",
    "not sure",
    "no idea",
    "hard to say",
    "depends",  # "depends on a few things, I'd have to look at my calendar"
    "have to check",
    "have to look",
    "need to check",
    "couldnt tell",  # TASK-063: "I couldn't tell you", "no sabría decirle"
    "cant tell",
    "cant say",
    "cant really say",
    "wouldnt know",
    "no lo se",
    "no sabria",
    "nao saberia",
    "depende",
    "tengo que ver",
    "tengo que mirar",
    "tendria que ver",
    "tenho que ver",
    "teria que ver",
    "no se",
    "ni idea",
    "tu decide",
    "tu decides",
    "usted decide",
    "decide tu",
    "da igual",
    "lo que veas",
    "lo que sea",
    "lo que quieras",
    "no estoy segur",
    "como quieras",
    "me da igual",
    "nao sei",
    "sei la",
    "voce que sabe",
    "vc que sabe",
    "tanto faz",
    "voce decide",
    "vc decide",
    "nao tenho certeza",
    "como quiser",
    "tanto me faz",
    # The problem went away: "never mind, it works now", "olvídelo", "deixa pra lá" (TASK-074).
    "never mind",
    "nevermind",
    "it works now",
    "works now",
    "its fixed",
    "figured it out",
    "olvidelo",
    "olvidalo",
    "ya funciona",
    "deixa pra la",
    "ja funciona",
    "esquece",
)
# Messages that answer nothing on their own.
_NOTHING = _words(
    "ok,okay,thanks,thank you,ty,hmm,lol,haha,no,nope,no thanks,"
    "gracias,vale,jaja,jajaja,nada,obrigado,obrigada,valeu,kkk,kkkk,nao,ta"
)


def gives_an_answer(utterance: str) -> bool:
    """The customer answered the question they were asked, in their own words ("I need it
    before my trip on Saturday", "sin apuro"), so the model may read the value from it (code reads
    it back for a yes). Not an answer: a deferral ("you decide", "tanto faz"), a bare yes, no or
    thanks, only a question about something else, or another detail (an order number or email)
    instead (TASK-056)."""
    rest = without_unrelated_questions(utterance)
    key = phrase_key(rest)
    if not key or key in _NOTHING or prefixed_orders(rest) or emails_in(rest):
        return False
    if is_plain_yes(rest) or "?" in rest:
        # A bare yes, or a message with a question in it ("¿y ustedes hacen envíos a Ushuaia?
        # para una próxima compra"): the usual check decides, not the model's reading.
        return False
    padded = f" {key} "
    return not any(f" {phrase}" in padded for phrase in _DEFERRALS)


# The agent's own questions (TASK-071): which field its last reply asked for, when the model asked
# for one out of code's order. Only the urgency matters: an own-words answer to it is trusted.
_URGENCY_WORD = re.compile(r"\burgen(?:t|te|tes|cy|cia|cias)\b")
_OTHER_FIELD_ASKED = re.compile(
    r"\b(?:what happened|what went wrong|describe|describ\w*|descrev\w*|"
    r"que (?:paso|ocurrio|sucedio|problema)|o que (?:aconteceu|houve)|qual (?:foi )?o problema|"
    r"order number|numero de pedido|numero do pedido)\b"
)


def asks_only_urgency(reply: str) -> bool:
    """The reply's question asks how urgent the problem is and for no other required field
    ("¿Con qué urgencia lo necesita?", not "what happened and how urgent is it?")."""
    questions = [s for s in re.split(r"(?<=[.!?])\s+", reply) if "?" in s]
    asked = phrase_key(" ".join(questions))
    return bool(_URGENCY_WORD.search(asked)) and not _OTHER_FIELD_ASKED.search(asked)
