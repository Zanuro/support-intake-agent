"""Every line code writes for the customer, in English, Spanish and Portuguese (PRD 003, ADR-L).

The read-back gates submission, so its wording stays code-owned in every language instead of being
left to the model. `line(key, language, **values)` picks the conversation language's text and falls
back to English for a language or entry that is missing (a unit test fails first for any key
without all three). Field words (label, question, hint) and the customer wording of enum values are
English in the field specs (`domain/fields.py`) and translated here. Pure data + lookups.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from intake_agent.domain.fields import (
    SPECS_BY_NAME,
    Category,
    FieldName,
    ReasonCode,
    Urgency,
)
from intake_agent.domain.language import Language, supported

EN, ES, PT = Language.EN, Language.ES, Language.PT


class Line(StrEnum):
    UNKNOWN_POLICY = "unknown_policy"
    GREETING = "greeting"
    READ_BACK_OPENING = "read_back_opening"
    READ_BACK_ORDER = "read_back_order"
    READ_BACK_WHAT = "read_back_what"
    READ_BACK_PUT_DOWN = "read_back_put_down"
    READ_BACK_NAME = "read_back_name"
    READ_BACK_EMAIL = "read_back_email"
    CONFIRM_QUESTION = "confirm_question"
    CLOSING_CONFIRMED = "closing_confirmed"
    CLOSING_ADDED_EMAIL = "closing_added_email"  # TASK-031: added with the yes, no read-back
    CLOSING_ADDED_NAME = "closing_added_name"
    MODEL_FAILURE_GOODBYE = "model_failure_goodbye"
    STOP_REASK_CAP = "stop_reask_cap"
    STOP_TURN_CAP = "stop_turn_cap"
    STOP_LLM_CALL_CAP = "stop_llm_call_cap"
    STOP_CANNOT_PROVIDE = "stop_cannot_provide"
    STOP_OUT_OF_SCOPE = "stop_out_of_scope"
    STOP_CUSTOMER_LEFT = "stop_customer_left"
    SAVED_NOT_CONFIRMED = "saved_not_confirmed"
    SAVED_MISSING = "saved_missing"
    LIST_AND = "list_and"
    GOODBYE = "goodbye"
    MODEL_FAILED = "model_failed"
    RATE_LIMITED = "rate_limited"
    RETRY_LATER = "retry_later"
    RETRY_MINUTE = "retry_minute"
    RETRY_MINUTES = "retry_minutes"
    DIDNT_GET_THAT = "didnt_get_that"
    DIDNT_CATCH = "didnt_catch"
    DIDNT_CATCH_HANDS_FREE = "didnt_catch_hands_free"  # TASK-032: no Enter to press
    OFFER_TYPING = "offer_typing"
    CANNOT_HEAR = "cannot_hear"
    VOICE_UNAVAILABLE = "voice_unavailable"
    SAVE_FAILED = "save_failed"
    SAVED_TO_FALLBACK = "saved_to_fallback"
    ORDER_NUMBER_NOT_HEARD = "order_number_not_heard"
    EMAIL_NOT_HEARD = "email_not_heard"
    URGENCY_NOT_STATED = "urgency_not_stated"  # TASK-031
    RECALL_TICKET = "recall_ticket"  # PRD 005: an earlier contact, recalled by code
    RECALL_TICKET_SHORT = "recall_ticket_short"  # TASK-024: no issue line without the email
    RECALL_UNFINISHED = "recall_unfinished"
    RECALL_UNFINISHED_BLANK = "recall_unfinished_blank"
    REVIEW_OFFER = "review_offer"
    REVIEW_OFFER_REQUESTED = "review_offer_requested"  # TASK-054: the model heard a request
    REVIEW_SAVED = "review_saved"
    REVIEW_LOCAL = "review_local"
    REVIEW_FAILED = "review_failed"
    WHAT_TO_CHANGE = "what_to_change"  # TASK-074: a bare no to the read-back
    RESUME_QUESTION = "resume_question"
    RESTORED = "restored"
    RECALL_QUESTION = "recall_question"
    WHEN_TODAY = "when_today"
    WHEN_DATE = "when_date"


CATALOG: Mapping[Line, Mapping[Language, str]] = {
    Line.UNKNOWN_POLICY: {
        EN: "I don\x27t have that information. Our support team can follow up.",
        ES: "No tengo esa información. Nuestro equipo de soporte puede revisarlo.",
        PT: "Não tenho essa informação. Nossa equipe de suporte pode verificar.",
    },
    Line.GREETING: {
        EN: "Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and "
        "how urgent it is. Let's start with your order number: it looks like NG-123456.",
        ES: "Hola, le atiende el soporte de Nimbus Gear. Necesitaré su número de pedido, qué "
        "salió mal y qué tan urgente es. Empecemos por su número de pedido: tiene la forma "
        "NG-123456.",
        PT: "Olá, aqui é o suporte da Nimbus Gear. Vou precisar do número do seu pedido, do que "
        "deu errado e da urgência. Vamos começar pelo número do pedido: ele tem a forma "
        "NG-123456.",
    },
    Line.READ_BACK_OPENING: {
        EN: "Let me read your ticket back.",
        ES: "Le leo su ticket.",
        PT: "Vou ler o seu ticket.",
    },
    Line.READ_BACK_ORDER: {EN: "Order {order}.", ES: "Pedido {order}.", PT: "Pedido {order}."},
    Line.READ_BACK_WHAT: {
        EN: 'What happened: "{description}"',
        ES: 'Lo que pasó: "{description}"',
        PT: 'O que aconteceu: "{description}"',
    },
    Line.READ_BACK_PUT_DOWN: {
        EN: "I've put it down as {category}, with {urgency}.",
        ES: "Lo he registrado como {category}, con {urgency}.",
        PT: "Registrei como {category}, com {urgency}.",
    },
    Line.READ_BACK_NAME: {EN: "Name: {name}.", ES: "Nombre: {name}.", PT: "Nome: {name}."},
    Line.READ_BACK_EMAIL: {EN: "Email: {email}.", ES: "Correo: {email}.", PT: "E-mail: {email}."},
    Line.CONFIRM_QUESTION: {
        EN: "Is that all correct? Say yes and I'll submit it, or tell me what to change.",
        ES: "¿Es todo correcto? Diga sí y lo envío, o dígame qué cambiar.",
        PT: "Está tudo certo? Diga sim e eu envio, ou me diga o que mudar.",
    },
    Line.CLOSING_CONFIRMED: {
        EN: "Thank you, your ticket is submitted. Your ticket number is {ticket_id}, that's "
        "{spelled}. Our support team will follow up. Goodbye!",
        ES: "Gracias, su ticket está enviado. Su número de ticket es {ticket_id}, es decir, "
        "{spelled}. Nuestro equipo de soporte se pondrá en contacto. ¡Adiós!",
        PT: "Obrigado, seu ticket foi enviado. O número do seu ticket é {ticket_id}, ou seja, "
        "{spelled}. Nossa equipe de suporte vai entrar em contato. Tchau!",
    },
    Line.CLOSING_ADDED_EMAIL: {
        EN: "We'll reach you at {email}.",
        ES: "Le escribiremos a {email}.",
        PT: "Falaremos com você pelo e-mail {email}.",
    },
    Line.CLOSING_ADDED_NAME: {
        EN: "I've put the ticket under the name {name}.",
        ES: "He puesto el ticket a nombre de {name}.",
        PT: "Coloquei o ticket no nome de {name}.",
    },
    Line.MODEL_FAILURE_GOODBYE: {
        EN: "I'm sorry, I'm having technical problems and can't continue right now, so I'll stop "
        "here. What you've told me so far is saved, but no ticket was submitted. Please try "
        "again a little later. Goodbye!",
        ES: "Lo siento, tengo problemas técnicos y no puedo continuar ahora, así que lo dejo "
        "aquí. Lo que me ha dicho está guardado, pero no se envió ningún ticket. Por favor, "
        "inténtelo un poco más tarde. ¡Adiós!",
        PT: "Desculpe, estou com problemas técnicos e não consigo continuar agora, então vou "
        "parar por aqui. O que você me disse está salvo, mas nenhum ticket foi enviado. Por "
        "favor, tente de novo um pouco mais tarde. Tchau!",
    },
    Line.STOP_REASK_CAP: {
        EN: "I'm sorry, I still couldn't get what I need, so I'll stop here.",
        ES: "Lo siento, sigo sin conseguir lo que necesito, así que lo dejo aquí.",
        PT: "Desculpe, ainda não consegui o que preciso, então vou parar por aqui.",
    },
    Line.STOP_TURN_CAP: {
        EN: "We've been at this for a while, so I'll stop here.",
        ES: "Llevamos un buen rato con esto, así que lo dejo aquí.",
        PT: "Já estamos nisso há um tempo, então vou parar por aqui.",
    },
    Line.STOP_LLM_CALL_CAP: {
        EN: "Sorry, I'm having technical trouble with this conversation, so I'll stop here.",
        ES: "Lo siento, tengo problemas técnicos con esta conversación, así que lo dejo aquí.",
        PT: "Desculpe, estou com problemas técnicos nesta conversa, então vou parar por aqui.",
    },
    Line.STOP_CANNOT_PROVIDE: {
        EN: "No problem, we can stop here.",
        ES: "No hay problema, podemos dejarlo aquí.",
        PT: "Sem problema, podemos parar por aqui.",
    },
    Line.STOP_OUT_OF_SCOPE: {
        EN: "That isn't something I can file as a support ticket, so I'll stop here.",
        ES: "Eso no es algo que pueda registrar como ticket de soporte, así que lo dejo aquí.",
        PT: "Isso não é algo que eu possa registrar como ticket de suporte, então vou parar por "
        "aqui.",
    },
    Line.STOP_CUSTOMER_LEFT: {
        EN: "Okay, we'll stop here.",
        ES: "De acuerdo, lo dejamos aquí.",
        PT: "Tudo bem, vamos parar por aqui.",
    },
    Line.SAVED_NOT_CONFIRMED: {
        EN: "Your details are saved, but the ticket was not confirmed, so it is not submitted.",
        ES: "Sus datos están guardados, pero el ticket no se confirmó, así que no se ha enviado.",
        PT: "Seus dados estão salvos, mas o ticket não foi confirmado, então não foi enviado.",
    },
    Line.SAVED_MISSING: {
        EN: "What you've told me so far is saved, but it is not submitted yet. The ticket still "
        "needs: {named}. Please contact us again when you have it.",
        ES: "Lo que me ha dicho hasta ahora está guardado, pero todavía no se ha enviado. Al "
        "ticket aún le falta: {named}. Por favor, contáctenos de nuevo cuando lo tenga.",
        PT: "O que você me disse até agora está salvo, mas ainda não foi enviado. O ticket ainda "
        "precisa de: {named}. Por favor, fale com a gente de novo quando tiver.",
    },
    Line.LIST_AND: {EN: "and", ES: "y", PT: "e"},
    Line.GOODBYE: {EN: "Goodbye!", ES: "¡Adiós!", PT: "Tchau!"},
    Line.MODEL_FAILED: {
        EN: "Sorry, I had a technical problem and missed that. Could you say it again?",
        ES: "Lo siento, tuve un problema técnico y no lo capté. ¿Podría repetirlo?",
        PT: "Desculpe, tive um problema técnico e não entendi. Pode repetir?",
    },
    Line.RATE_LIMITED: {
        EN: "The demo's AI has reached its shared usage limit. {retry} "
        "To request human review now, say “I want to speak to a person.”",
        ES: "La IA de la demo ha alcanzado su límite de uso compartido. {retry} "
        "Para solicitar una revisión humana ahora, diga «Quiero hablar con una persona».",
        PT: "A IA da demonstração atingiu seu limite de uso compartilhado. {retry} "
        "Para solicitar uma revisão humana agora, diga “Quero falar com uma pessoa”.",
    },
    Line.RETRY_LATER: {
        EN: "Resend your last message later.",
        ES: "Vuelva a enviar su último mensaje más tarde.",
        PT: "Reenvie sua última mensagem mais tarde.",
    },
    Line.RETRY_MINUTE: {
        EN: "Resend your last message in about a minute.",
        ES: "Vuelva a enviar su último mensaje en un minuto aproximadamente.",
        PT: "Reenvie sua última mensagem em cerca de um minuto.",
    },
    Line.RETRY_MINUTES: {
        EN: "Resend your last message in about {minutes} minutes.",
        ES: "Vuelva a enviar su último mensaje en unos {minutes} minutos.",
        PT: "Reenvie sua última mensagem em cerca de {minutes} minutos.",
    },
    Line.DIDNT_GET_THAT: {
        EN: "Sorry, I didn't quite get that.",
        ES: "Perdone, no lo entendí bien.",
        PT: "Desculpe, não entendi bem.",
    },
    Line.DIDNT_CATCH: {
        EN: "Sorry, I didn't catch that. Please press Enter and say it again.",
        ES: "Perdone, no le entendí. Pulse Enter y dígalo otra vez.",
        PT: "Desculpe, não entendi. Aperte Enter e diga de novo.",
    },
    Line.DIDNT_CATCH_HANDS_FREE: {
        EN: "Sorry, I didn't catch that. Please say it again.",
        ES: "Perdone, no le entendí. Dígalo otra vez, por favor.",
        PT: "Desculpe, não entendi. Diga de novo, por favor.",
    },
    Line.OFFER_TYPING: {
        EN: "Sorry, I still didn't catch that. You can also type your answer and press Enter.",
        ES: "Perdone, sigo sin entenderle. También puede escribir su respuesta y pulsar Enter.",
        PT: "Desculpe, ainda não entendi. Você também pode digitar sua resposta e apertar Enter.",
    },
    Line.CANNOT_HEAR: {
        EN: "Sorry, I couldn't hear you. You can type your answer and press Enter.",
        ES: "Perdone, no pude oírle. Puede escribir su respuesta y pulsar Enter.",
        PT: "Desculpe, não consegui ouvir você. Você pode digitar sua resposta e apertar Enter.",
    },
    Line.VOICE_UNAVAILABLE: {
        EN: "(the voice is not available for this reply; please read it above)",
        ES: "(la voz no está disponible para esta respuesta; por favor, léala arriba)",
        PT: "(a voz não está disponível para esta resposta; por favor, leia acima)",
    },
    Line.SAVE_FAILED: {
        EN: "Sorry, I couldn't save our conversation because of a technical problem. Please "
        "contact Nimbus Gear support directly so nothing gets lost.",
        ES: "Lo siento, no pude guardar nuestra conversación por un problema técnico. Por favor, "
        "contacte directamente con el soporte de Nimbus Gear para que no se pierda nada.",
        PT: "Desculpe, não consegui salvar nossa conversa por um problema técnico. Por favor, "
        "entre em contato direto com o suporte da Nimbus Gear para que nada se perca.",
    },
    Line.SAVED_TO_FALLBACK: {
        EN: "Note: I couldn't save our conversation in the usual place, so it is saved here "
        "instead: {location}",
        ES: "Nota: no pude guardar nuestra conversación en el lugar habitual, así que está "
        "guardada aquí: {location}",
        PT: "Observação: não consegui salvar nossa conversa no lugar de sempre, então ela está "
        "salva aqui: {location}",
    },
    Line.ORDER_NUMBER_NOT_HEARD: {
        EN: "I didn't hear that order number from you. Please tell me your order number: NG- "
        "followed by 6 digits.",
        ES: "No le oí ese número de pedido. Por favor, dígame su número de pedido: NG- seguido "
        "de 6 dígitos.",
        PT: "Não ouvi esse número de pedido de você. Por favor, me diga o número do seu pedido: "
        "NG- seguido de 6 dígitos.",
    },
    Line.EMAIL_NOT_HEARD: {
        EN: "I didn't hear that email address from you. What email can we reach you at?",
        ES: "No le oí esa dirección de correo. ¿A qué correo podemos escribirle?",
        PT: "Não ouvi esse e-mail de você. Em qual e-mail podemos falar com você?",
    },
    Line.URGENCY_NOT_STATED: {
        EN: "You haven't told me how urgent it is yet.",
        ES: "Todavía no me ha dicho qué tan urgente es.",
        PT: "Você ainda não me disse qual é a urgência.",
    },
    Line.RECALL_TICKET: {
        EN: 'I see you contacted us {when} about {category}: ticket {ticket_id}, "{issue}".',
        ES: 'Veo que nos contactó {when} por {category}: ticket {ticket_id}, "{issue}".',
        PT: "Vejo que você falou com a gente {when} sobre {category}: ticket {ticket_id}, "
        '"{issue}".',
    },
    Line.RECALL_TICKET_SHORT: {
        EN: "I see you contacted us {when} about {category}: ticket {ticket_id}.",
        ES: "Veo que nos contactó {when} por {category}: ticket {ticket_id}.",
        PT: "Vejo que você falou com a gente {when} sobre {category}: ticket {ticket_id}.",
    },
    Line.RECALL_UNFINISHED: {
        EN: 'I see you contacted us {when} about "{issue}", but that request wasn\'t finished.',
        ES: 'Veo que nos contactó {when} por "{issue}", pero esa solicitud no se terminó.',
        PT: 'Vejo que você falou com a gente {when} sobre "{issue}", mas essa solicitação não '
        "foi concluída.",
    },
    Line.RECALL_UNFINISHED_BLANK: {
        EN: "I see you contacted us {when}, but that request wasn't finished.",
        ES: "Veo que nos contactó {when}, pero esa solicitud no se terminó.",
        PT: "Vejo que você falou com a gente {when}, mas essa solicitação não foi concluída.",
    },
    Line.REVIEW_OFFER: {
        EN: "I hear how frustrating this is. Would you like a human to review your case?",
        ES: "Entiendo su frustración. ¿Quiere que una persona revise su caso?",
        PT: "Entendo sua frustração. Quer que uma pessoa revise seu caso?",
    },
    Line.REVIEW_OFFER_REQUESTED: {
        EN: "I can pass your case to a person on our team. Would you like that?",
        ES: "Puedo pasar su caso a una persona de nuestro equipo. ¿Quiere que lo haga?",
        PT: "Posso passar seu caso para uma pessoa da nossa equipe. Quer que eu faça isso?",
    },
    Line.REVIEW_SAVED: {
        EN: "Your request is in the human review queue. Your reference is {reference}.",
        ES: "Su solicitud está en la cola de revisión humana. Su referencia es {reference}.",
        PT: "Sua solicitação está na fila de revisão humana. Sua referência é {reference}.",
    },
    Line.REVIEW_LOCAL: {
        EN: "Your case is marked for human review and saved for our support team.",
        ES: "Su caso queda marcado para revisión humana y guardado para nuestro equipo de soporte.",
        PT: "Seu caso foi marcado para revisão humana e salvo para nossa equipe de suporte.",
    },
    Line.REVIEW_FAILED: {
        EN: "I couldn't queue your request for human review. Please try again.",
        ES: "No pude enviar su solicitud para revisión humana. Inténtelo de nuevo.",
        PT: "Não consegui enviar sua solicitação para revisão humana. Tente novamente.",
    },
    Line.WHAT_TO_CHANGE: {
        EN: "No problem. What should I change?",
        ES: "De acuerdo. ¿Qué debo cambiar?",
        PT: "Tudo bem. O que devo mudar?",
    },
    Line.RESUME_QUESTION: {
        EN: "Continue the same issue using the saved ticket fields, or start something new?",
        ES: "¿Quiere continuar el mismo problema con los datos guardados o empezar uno nuevo?",
        PT: "Quer continuar o mesmo problema com os dados salvos ou começar um novo?",
    },
    Line.RESTORED: {
        EN: "I've restored the saved ticket fields.",
        ES: "He recuperado los datos guardados de la solicitud.",
        PT: "Recuperei os dados salvos da solicitação.",
    },
    Line.RECALL_QUESTION: {
        EN: "Is this about the same issue, or something new?",
        ES: "¿Es por el mismo problema o por algo nuevo?",
        PT: "É sobre o mesmo problema ou algo novo?",
    },
    Line.WHEN_TODAY: {EN: "earlier today", ES: "hoy más temprano", PT: "hoje mais cedo"},
    Line.WHEN_DATE: {EN: "on {day} {month}", ES: "el {day} de {month}", PT: "em {day} de {month}"},
}

MONTHS: Mapping[Language, tuple[str, ...]] = {
    EN: (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ),
    ES: (
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ),
    PT: (
        "janeiro",
        "fevereiro",
        "março",
        "abril",
        "maio",
        "junho",
        "julho",
        "agosto",
        "setembro",
        "outubro",
        "novembro",
        "dezembro",
    ),
}


def translate(entries: Mapping[Language, str], language: str) -> str:
    """The entry for `language`, or the English one when that language has none."""
    return entries.get(supported(language) or EN) or entries[EN]


def line(key: Line, language: str, **values: str) -> str:
    """A catalog line in the conversation language, with its {placeholders} filled in."""
    text = translate(CATALOG[key], language)
    return text.format(**values) if values else text


def provider_limit_reply(language: str, retry_after_s: float | None) -> str:
    """Give the upstream retry estimate in rounded-up minutes when one is available."""
    retry = line(Line.RETRY_LATER, language)
    if retry_after_s is not None and math.isfinite(retry_after_s) and retry_after_s > 0:
        minutes = math.ceil(retry_after_s / 60)
        key = Line.RETRY_MINUTE if minutes == 1 else Line.RETRY_MINUTES
        retry = line(key, language, minutes=str(minutes))
    return line(Line.RATE_LIMITED, language, retry=retry)


@dataclass(frozen=True)
class FieldWords:
    label: str  # how the field is named, e.g. "order number"
    question: str  # how to ask for it when no model reply is usable
    hint: str  # what a valid value looks like


FIELD_WORDS: Mapping[Language, Mapping[FieldName, FieldWords]] = {
    ES: {
        FieldName.ORDER_NUMBER: FieldWords(
            "número de pedido",
            "¿Me puede decir su número de pedido?",
            "Un número de pedido es NG- seguido de 6 dígitos, por ejemplo NG-123456.",
        ),
        FieldName.DESCRIPTION: FieldWords(
            "descripción",
            "¿Me puede contar qué salió mal?",
            "Por favor, describa lo que pasó en una frase, por ejemplo qué artículo y qué le pasa.",
        ),
        FieldName.CATEGORY: FieldWords(
            "tipo de problema",
            "¿Qué tipo de problema es, por ejemplo un artículo dañado o un retraso en el envío?",
            "El tipo de problema es uno de estos: retraso en el envío, artículo dañado, artículo "
            "equivocado, devolución o reembolso, facturación, cuenta u otro.",
        ),
        FieldName.URGENCY: FieldWords(
            "urgencia",
            "¿Qué tan urgente es: baja, media, alta o crítica?",
            "La urgencia es baja, media, alta o crítica.",
        ),
        FieldName.CUSTOMER_NAME: FieldWords(
            "nombre",
            "¿Qué nombre pongo en el ticket?",
            "Por favor, dígame el nombre para el ticket.",
        ),
        FieldName.CONTACT_EMAIL: FieldWords(
            "correo electrónico",
            "¿A qué correo electrónico podemos escribirle?",
            "Un correo electrónico tiene la forma nombre@ejemplo.com.",
        ),
    },
    PT: {
        FieldName.ORDER_NUMBER: FieldWords(
            "número do pedido",
            "Pode me dizer o número do seu pedido?",
            "Um número de pedido é NG- seguido de 6 dígitos, por exemplo NG-123456.",
        ),
        FieldName.DESCRIPTION: FieldWords(
            "descrição",
            "Pode me contar o que deu errado?",
            "Por favor, descreva o que aconteceu em uma frase, por exemplo qual item e o que há "
            "de errado.",
        ),
        FieldName.CATEGORY: FieldWords(
            "tipo de problema",
            "Que tipo de problema é, por exemplo um item danificado ou um atraso na entrega?",
            "O tipo de problema é um destes: atraso na entrega, item danificado, item errado, "
            "devolução ou reembolso, cobrança, conta ou outro.",
        ),
        FieldName.URGENCY: FieldWords(
            "urgência",
            "Qual é a urgência: baixa, média, alta ou crítica?",
            "A urgência é baixa, média, alta ou crítica.",
        ),
        FieldName.CUSTOMER_NAME: FieldWords(
            "nome",
            "Que nome coloco no ticket?",
            "Por favor, me diga o nome para o ticket.",
        ),
        FieldName.CONTACT_EMAIL: FieldWords(
            "e-mail",
            "Em qual e-mail podemos falar com você?",
            "Um e-mail tem o formato nome@exemplo.com.",
        ),
    },
}

# How category and urgency values are said to the customer (English: the field specs).
VALUE_WORDS: Mapping[Language, Mapping[str, str]] = {
    ES: {
        Category.SHIPPING_DELAY: "un retraso en el envío",
        Category.DAMAGED_ITEM: "un artículo dañado",
        Category.WRONG_ITEM: "un artículo equivocado",
        Category.RETURN_REFUND: "una devolución o reembolso",
        Category.BILLING: "un problema de facturación",
        Category.ACCOUNT: "un problema con la cuenta",
        Category.OTHER: "otro tipo de problema",
        Urgency.LOW: "urgencia baja",
        Urgency.MEDIUM: "urgencia media",
        Urgency.HIGH: "urgencia alta",
        Urgency.CRITICAL: "urgencia crítica",
    },
    PT: {
        Category.SHIPPING_DELAY: "um atraso na entrega",
        Category.DAMAGED_ITEM: "um item danificado",
        Category.WRONG_ITEM: "um item errado",
        Category.RETURN_REFUND: "uma devolução ou reembolso",
        Category.BILLING: "um problema de cobrança",
        Category.ACCOUNT: "um problema na conta",
        Category.OTHER: "outro tipo de problema",
        Urgency.LOW: "urgência baixa",
        Urgency.MEDIUM: "urgência média",
        Urgency.HIGH: "urgência alta",
        Urgency.CRITICAL: "urgência crítica",
    },
}


def field_words(field: FieldName, language: str) -> FieldWords:
    """The field's label, question and hint in the conversation language (English: its spec)."""
    translated = FIELD_WORDS.get(supported(language) or EN, {})
    if field in translated:
        return translated[field]
    spec = SPECS_BY_NAME[field]
    return FieldWords(spec.label, spec.question, spec.hint)


def say_value(field: FieldName, value: str, language: str) -> str:
    """A field value as the customer hears it: enums in their words, other values as stored."""
    translated = VALUE_WORDS.get(supported(language) or EN, {})
    if value in translated and SPECS_BY_NAME[field].value_labels:
        return translated[value]
    return SPECS_BY_NAME[field].say(value)


_NOT_HEARD: Mapping[FieldName, Line] = {
    FieldName.ORDER_NUMBER: Line.ORDER_NUMBER_NOT_HEARD,
    FieldName.CONTACT_EMAIL: Line.EMAIL_NOT_HEARD,
    FieldName.URGENCY: Line.URGENCY_NOT_STATED,
}
_UNHEARD = (ReasonCode.NOT_FROM_CUSTOMER, ReasonCode.NOT_STATED)


def rejection_hint(field: FieldName, reason: ReasonCode | None, hint: str, language: str) -> str:
    """The hint for a refused value in the conversation language. English keeps the validator's
    own hint (it may name what was heard, e.g. "I got 5 digits"); the translations give the
    field's general hint, or the "didn't hear that from you" line."""
    if supported(language) in (None, EN):
        return hint
    if reason in _UNHEARD and field in _NOT_HEARD:
        return line(_NOT_HEARD[field], language)
    return field_words(field, language).hint
