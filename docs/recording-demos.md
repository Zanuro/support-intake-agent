# Recording demos

## Demo

**Recorded demo: <https://nimbus-intake-demo.vercel.app/demo/>** — a 5.7-minute captioned video of
four real voice conversations on the **local open-source stack** (`qwen3:8b` via Ollama,
faster-whisper `small`, Kokoro int8, all on one laptop; no hosted model), with each conversation's
transcript and stored JSON record ([public/demo/records/](../public/demo/records/)). The customer is a
synthetic macOS voice (`say`) reading a script; everything after that is the product as it runs
(`make voice` in file-driven mode: `INTAKE_VOICE_INPUT_DIR` clips in, Kokoro replies written to
`INTAKE_VOICE_OUTPUT_DIR`). Each frame shows the speaker, what was said (the customer's line as
Whisper heard it) and the live ticket filled from the record's `field_events`.

1. **Happy path** (en): order number spoken digit by digit ("N G 4 8 2 9 1 3" → `NG-482913`) and an
   email (`hiker@example.com`), a damaged camping stove, "quite urgent" → `high`, code's read-back, "yes" → `complete`, ticket id
   spelled out.
2. **Invalid order number, then a correction** (en): "N G 1 2 3 4 5" is refused by code
   (`wrong_length`, shown on the panel) and re-asked with the format, the valid number is accepted;
   after the read-back "Actually, the urgency is medium, not high" → read back again → "yes" →
   `complete` with `medium` (the earlier `high` stays in `field_events`).
3. **Spanish + knowledge base** (es, `say -v Paulina`): replies and Kokoro's voice switch to Spanish;
   "¿Cuánto tarda un reembolso?" mid-intake is answered from the *Refund policy* article
   (`kb_lookups`), then the ticket is finished and confirmed with "Sí, correcto".
4. **Returning customer, remembered** (en, bonus B4): the customer of conversation 1 calls back with
   the same order number and email. Code finds the note conversation 1 left and says "I see you
   contacted us earlier today about a damaged item: ticket TKT-…, "The camping stove I received
   leaks gas at the valve…". Is this about the same issue, or something new?" (the issue line only
   because the email matches too, TASK-024). "Yes, it's the same stove…" is read by code: the new
   ticket gets `related_ticket_ids` = conversation 1's ticket, `previous_conversation_ids`, and
   `recall.same_issue = true`. The panel shows "Earlier ticket" from the recall turn and "linked,
   same issue" once the answer is read. Memory is JSON files that start blank for every recording;
   each attempt of this conversation starts from a copy of the memory conversation 1's kept run left
   (see [Recorded demo](design-notes.md#recorded-demo-prd-002-task-016) decisions).

**Regenerate:** `make demo` (macOS with `say`, ffmpeg, Ollama + `qwen3:8b`, the speech weights;
any of them missing → a labelled message and exit 2). It speaks the scripted lines
(`src/intake_agent/demo/conversations.json`) into clips, holds each conversation by voice, and keeps
the first run whose record shows the intended outcome (checked by code: status, values, the refusal,
the correction, the lookup, the recall and link to conversation 1's kept ticket, values that must
never be accepted, and audio that pairs one to one with the turns), up to 4 attempts; nothing is
edited. Then `scripts/make_demo.py` (Pillow via uv
inline metadata, not a project dependency) draws one frame per turn and ffmpeg builds
`public/demo/nimbus-demo.mp4` + `poster.png`; the page `public/demo/index.html` is generated.
`make demo ONLY=spanish_knowledge_base` re-records one conversation (`ONLY=happy_path` also re-records
`returning_customer`, whose recall names happy path's ticket). Last run (TASK-027): every conversation kept on its first attempt, 5 min 40 s of video (73 / 97 / 85 / 85 s), 6.3 MB, `make demo` about 2.5 min on the development Mac.

**Walkthrough of the live site** (same page, second video, 1 min 54 s, TASK-029): a browser
recording of <https://nimbus-intake-demo.vercel.app> on the hosted `qwen/qwen3.8-27b`. An invalid
order number ("58312") re-asked with the format, a knowledge-base question ("how long do refunds
take?") answered with "Sources: Refund policy", a correction after the read-back ("the urgency is
medium, not high"), ticket TKT-2R3P6P filed with the summary and the JSON record on the page; then
"New conversation" as a returning customer with the same order number and email: the earlier ticket
and its issue are recalled, "same issue" links the new ticket TKT-H37Y7Y to it (`related_ticket_ids`
shown in the record). Memory on Neon, nothing edited. Re-record: any browser recorder, saved as
`public/demo/web-walkthrough.mp4` (the page shows it when the file is there).

Try it yourself instead: `make chat` / `make voice` (local) or the [live demo](https://nimbus-intake-demo.vercel.app).
