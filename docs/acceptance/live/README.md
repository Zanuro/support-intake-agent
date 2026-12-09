# Acceptance run: hosted (2026-12-09 09:32 UTC)

Target: `https://nimbus-intake-demo.vercel.app` · chat model `qwen/qwen3.8-27b` · speech `groq:whisper-large-v3-turbo` · memory `postgres`. Written by `scripts/acceptance.py`; requirement ids are those in [Requirements coverage](../../evaluation-notes.md#requirements-coverage).

**5 of 5 cases passed every check.**

| Case | Requirements | What it shows | Result | Record |
|---|---|---|---|---|
| `en_all_fields_at_once` | C1 C2 C6 C8 | Every field in the first message; read-back; yes; stored record and summary | pass | [en_all_fields_at_once.json](en_all_fields_at_once.json) |
| `en_knowledge_question` | B3 | A policy question mid-intake is answered from the knowledge base, with its source | pass | [en_knowledge_question.json](en_knowledge_question.json) |
| `es_own_words_urgency` | B2 C1 | Spanish; the urgency answered in the customer's own words (TASK-056, TASK-063) | pass | [es_own_words_urgency.json](es_own_words_urgency.json) |
| `pt_full_conversation` | B2 | A whole conversation in Portuguese | pass | [pt_full_conversation.json](pt_full_conversation.json) |
| `voice_en_spoken_turns` | C10 | Spoken turns: browser-style webm/opus clips transcribed by the server's Whisper | pass | [voice_en_spoken_turns.json](voice_en_spoken_turns.json) |

## Transcripts

<details><summary><code>en_all_fields_at_once</code></summary>

- **agent:** Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how urgent it is. Let's start with your order number: it looks like NG-123456.
- **customer:** Hi, order NG-695826: the tent pole snapped the first night I used it. It's a damaged item and it's high urgency, my trip is on Friday.
- **agent:** Let me read your ticket back. Order NG-695826. What happened: "the tent pole snapped the first night I used it". I've put it down as a damaged item, with high urgency. Is that all correct? Say yes and I'll submit it, or tell me what to change.
- **customer:** yes
- **agent:** Thank you, your ticket is submitted. Your ticket number is TKT-QUMDTT, that's T K T, Q U M D T T. Our support team will follow up. Goodbye!

Status `complete` / `confirmed`; ticket `{"ticket_id": "TKT-QUMDTT", "order_number": "NG-695826", "description": "the tent pole snapped the first night I used it", "category": "damaged_item", "urgency": "high", "customer_name": null, "contact_email": null}`

- ✅ submitted after the confirmation
- ✅ transcript with timestamps
- ✅ summary with key points
- ✅ fields extracted
- ✅ urgency high

</details>

<details><summary><code>en_knowledge_question</code></summary>

- **agent:** Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how urgent it is. Let's start with your order number: it looks like NG-123456.
- **customer:** Hi, how long do refunds take once you get a return?
- **agent:** Our Refund policy article says the warehouse inspects the returned item within 3 business days of receiving it, the refund is sent the day the inspection passes, and banks usually take 5 to 10 business days to post it.

Now, about your ticket: could you tell me your order number? It looks like NG-123456.
- **customer:** OK, thanks. My order NG-123831 arrived with a dented cooking pot.
- **agent:** Got the order number and details. How urgent is this for you: low, medium, high or critical?
- **customer:** damaged item, low urgency
- **agent:** Let me read your ticket back. Order NG-123831. What happened: "Order NG-123831 arrived with a dented cooking pot." I've put it down as a damaged item, with low urgency. Is that all correct? Say yes and I'll submit it, or tell me what to change.
- **customer:** yes
- **agent:** Thank you, your ticket is submitted. Your ticket number is TKT-8XH97K, that's T K T, 8 X H 9 7 K. Our support team will follow up. Goodbye!

Status `complete` / `confirmed`; ticket `{"ticket_id": "TKT-8XH97K", "order_number": "NG-123831", "description": "Order NG-123831 arrived with a dented cooking pot.", "category": "damaged_item", "urgency": "low", "customer_name": null, "contact_email": null}`

- ✅ submitted after the confirmation
- ✅ transcript with timestamps
- ✅ summary with key points
- ✅ refund article searched

</details>

<details><summary><code>es_own_words_urgency</code></summary>

- **agent:** Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how urgent it is. Let's start with your order number: it looks like NG-123456.
- **customer:** Hola, mi pedido NG-291677 llegó con la linterna rota.
- **agent:** Gracias. ¿Qué tan urgente es para usted? Puede elegir: baja, media, alta o crítica.
- **customer:** la necesito para el sábado que me voy de acampada
- **agent:** Le leo su ticket. Pedido NG-291677. Lo que pasó: "Mi pedido NG-291677 llegó con la linterna rota". Lo he registrado como un artículo dañado, con urgencia alta. ¿Es todo correcto? Diga sí y lo envío, o dígame qué cambiar.
- **customer:** sí, correcto
- **agent:** Gracias, su ticket está enviado. Su número de ticket es TKT-2U3Q53, es decir, T K T, 2 U 3 Q 5 3. Nuestro equipo de soporte se pondrá en contacto. ¡Adiós!

Status `complete` / `confirmed`; ticket `{"ticket_id": "TKT-2U3Q53", "order_number": "NG-291677", "description": "Mi pedido NG-291677 llegó con la linterna rota", "category": "damaged_item", "urgency": "high", "customer_name": null, "contact_email": null}`

- ✅ submitted after the confirmation
- ✅ transcript with timestamps
- ✅ summary with key points
- ✅ Spanish conversation
- ✅ fields
- ✅ an urgency was saved

</details>

<details><summary><code>pt_full_conversation</code></summary>

- **agent:** Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how urgent it is. Let's start with your order number: it looks like NG-123456.
- **customer:** Olá, meu pedido NG-881674 chegou com a mochila rasgada.
- **agent:** Anotado. Como é urgente resolver essa troca? É de baixa, média, alta ou criticamente importante?
- **customer:** É um item danificado, urgência média.
- **agent:** Vou ler o seu ticket. Pedido NG-881674. O que aconteceu: "meu pedido NG-881674 chegou com a mochila rasgada". Registrei como um item danificado, com urgência média. Está tudo certo? Diga sim e eu envio, ou me diga o que mudar.
- **customer:** sim
- **agent:** Obrigado, seu ticket foi enviado. O número do seu ticket é TKT-K6TMDQ, ou seja, T K T, K 6 T M D Q. Nossa equipe de suporte vai entrar em contato. Tchau!

Status `complete` / `confirmed`; ticket `{"ticket_id": "TKT-K6TMDQ", "order_number": "NG-881674", "description": "meu pedido NG-881674 chegou com a mochila rasgada", "category": "damaged_item", "urgency": "medium", "customer_name": null, "contact_email": null}`

- ✅ submitted after the confirmation
- ✅ transcript with timestamps
- ✅ summary with key points
- ✅ Portuguese conversation
- ✅ fields

</details>

<details><summary><code>voice_en_spoken_turns</code></summary>

- **agent:** Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how urgent it is. Let's start with your order number: it looks like NG-123456.
- **customer:** My order number is NG-797499.
- **agent:** Thanks, got it. What item is it and what went wrong?
- **customer (spoken):** The tent pole snapped the first time I set it up.
- **agent:** Could you tell me what went wrong?
- **customer (spoken):** It's a damaged item. And it's medium urgency.
- **agent:** Let me read your ticket back. Order NG-797499. What happened: "The tent pole snapped the first time I set it up." I've put it down as a damaged item, with medium urgency. Is that all correct? Say yes and I'll submit it, or tell me what to change.
- **customer (spoken):** Yes, that's correct.
- **agent:** Thank you, your ticket is submitted. Your ticket number is TKT-G72QRG, that's T K T, G 7 2 Q R G. Our support team will follow up. Goodbye!

Status `complete` / `confirmed`; ticket `{"ticket_id": "TKT-G72QRG", "order_number": "NG-797499", "description": "The tent pole snapped the first time I set it up.", "category": "damaged_item", "urgency": "medium", "customer_name": null, "contact_email": null}`

- ✅ submitted after the confirmation
- ✅ transcript with timestamps
- ✅ summary with key points
- ✅ three spoken turns
- ✅ fields

</details>

