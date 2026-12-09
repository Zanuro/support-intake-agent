# Acceptance results

`scripts/acceptance.py` (`make acceptance`) runs every requirement of the brief and every bonus feature through the web API the page uses: a scripted customer per case, typed or spoken, then checks on the stored record. Order numbers are drawn fresh per run, so earlier runs never trigger the memory of a returning customer by accident. Spoken turns are macOS `say` clips encoded as webm/opus, the format the browser records, and transcribed by the server's Whisper.

| Run | Where | Models | Result |
| --- | --- | --- | --- |
| [Local](local/README.md) | `make web` on this machine | qwen3:8b on Ollama, faster-whisper small, file memory | **17 of 17 cases passed** |
| [Live](live/README.md) | [nimbus-intake-demo.vercel.app](https://nimbus-intake-demo.vercel.app) | qwen/qwen3.8-27b on Groq (fallback openai/gpt-oss-20b), Groq Whisper, Neon memory | **5 of 5 cases passed** (second attempt; see below) |

Both runs are from 2026-12-09, on `main` after TASK-070 (the local one on its branch, the same code). Each report lists every case with the requirements it covers, the checks, the stored record (JSON) and the full transcript.

What the cases cover:

| Requirement (brief) | Cases |
| --- | --- |
| Natural conversation, collecting the four fields | `en_all_fields_at_once`, `en_one_field_at_a_time`, `en_off_topic_and_small_talk` |
| Extract and validate; invalid input | `en_invalid_order_number`, `en_prompt_injection`, `voice_silence` |
| Context and corrections | `en_correction_after_read_back` |
| JSON storage, validation, summary | every record; `en_customer_leaves_early` for an unfinished one |
| Speech to text and text to speech | `voice_en_spoken_turns`, `voice_es_spoken_turns`, `voice_silence` |
| Bonus: knowledge base | `en_knowledge_question`, `es_knowledge_question` |
| Bonus: frustration and human review | `en_asks_for_a_person` |
| Bonus: memory across conversations | `memory_same_issue`, `memory_new_issue` |
| Bonus: languages | `es_own_words_urgency`, `es_knowledge_question`, `pt_full_conversation`, `voice_es_spoken_turns` |

On 2026-12-09 the first live attempt passed 4 of 5. In `es_own_words_urgency` ([its record](live/first-attempt/es_own_words_urgency.json)) the hosted model saved the order number and category but not the description, then asked for the urgency. Code expects the answer to the first missing field (the description), so it did not treat "la necesito para el sábado" as an urgency answer and refused the model's level as not stated; the next turn was rate limited and the fallback model's reply was cut off. The customer said "sí, correcto" to a question, the input ended, and nothing was submitted. A second attempt a minute later passed 5 of 5. The gap, code's expected question differing from the one the model asked, is listed under the known limitations.

The live run is a smaller set because every conversation spends the free Groq quota, which is limited per minute. The first live attempt sent its cases back to back and lost two of five to that limit: both the main and the fallback model were throttled in the middle of a turn, so the customer got code's fallback question instead of a saved value. With a minute between cases (`PAUSE=60`) all five passed; four turns were still answered by the fallback model. The records show this in `errors[]` as `model_fallback`.

Run it again:

```bash
# local: start the web app on the real models first (README "Run locally")
make acceptance OUT=docs/acceptance/local
# live: the page password in a file, never on the command line
make acceptance URL=https://nimbus-intake-demo.vercel.app PASSWORD_FILE=~/.nimbus-page-password CASES=live PAUSE=60 OUT=docs/acceptance/live
```

The model answers differently from run to run; a failed check is reported in the table, not hidden.
