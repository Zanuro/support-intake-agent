# Running

## Setup

Prerequisites: [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12), macOS on Apple Silicon for
voice (the text chat and tests also run on Linux), Docker only for the container lanes.

```bash
git clone https://github.com/Zanuro/support-intake-agent.git
cd support-intake-agent
make setup            # = uv sync --extra local: Python 3.12 + deps (local speech stack included) into .venv
cp .env.example .env  # optional; every setting has a default. Env vars override .env
make check            # format + lint + typecheck
make test             # hermetic unit tests (Fakes, no network, ~6 s)
make docker-test      # same gate inside a clean Linux container
make chat             # offline text chat with the Fake model, no downloads needed
make web              # the web page + API on http://localhost:8000 (offline Fakes; Groq: see Hosting)
make test-e2e         # browser tests of the web page in Chromium (Playwright; downloads Chromium once, ~25 s)
```

Real conversations use local open-source models only, so no API keys are needed:

```bash
brew install ollama && brew services start ollama   # LLM runtime (or `ollama serve` in a separate terminal)
ollama pull qwen3:8b                  # ~5 GB, default conversation + summary model
INTAKE_USE_FAKES=false make chat      # text chat with the local model (first turn loads it, ~10 s)
make voice                            # push-to-talk voice conversation (always the real models)
make voice HANDS_FREE=1               # hands-free: listens after each reply, sends after ~0.8 s of silence
make test-integration                 # real-model tests (LLM + speech) + the PRD scenarios once
make docker-test-integration          # the same lane in a container; Ollama stays on the host
make scenarios                        # the PRD scenarios N=3 times on the real models: pass-rate table
make eval                             # all eval suites → docs/evals/<date>-<model>.md + .json (SUITE=… MODELS="a b")
```

**Hosted model (optional, PRD 002).** The same chat can run on an open-weight model served by any
OpenAI-compatible endpoint, Groq's free tier by default (only the composition root changes; local
stays the default):

```bash
INTAKE_USE_FAKES=false INTAKE_LLM_PROVIDER=openai_compatible \
INTAKE_LLM_MODEL=qwen/qwen3.8-27b INTAKE_SUMMARY_MODEL=qwen/qwen3.8-27b \
INTAKE_LLM_API_KEY=<your Groq key> make chat     # INTAKE_LLM_BASE_URL for another endpoint
```

With Ollama stopped or the model not pulled, `INTAKE_USE_FAKES=false make chat` exits with
`Cannot start: …` and the exact command to run. Records land in
`data/conversations/<date>/<id>.json` (`INTAKE_DATA_DIR`); all settings are listed in
[.env.example](../.env.example).

Speech (faster-whisper STT, Kokoro TTS) and the audio devices (sounddevice) install with
`make setup` (the `local` extra: `uv sync --extra local`; the hosted web demo installs without it,
so a plain `uv sync` serves the web API but not `make voice`); espeak-ng ships inside
`kokoro-onnx`, so no system package is needed. The weights download on first use into
`~/.cache/intake-agent/` (`INTAKE_SPEECH_CACHE_DIR`): Whisper `small` ~470 MB from Hugging Face,
Kokoro int8 model + voices ~120 MB from the kokoro-onnx GitHub release. The first
`make test-integration` downloads them; `make docker-test-integration` mounts the same folder.
`INTAKE_STT_DEVICE=auto` (the default since TASK-032) recognises on `mps` on Apple Silicon and on
`cpu` elsewhere; when the experimental Metal backend fails to load or to recognise, the same audio is
recognised on cpu and the rest of the conversation stays there (`cpu` / `mps` force one).

**Voice controls (TASK-032).** Push-to-talk: Enter starts and Enter stops the recording; typing a
line answers by text. Pressing Enter (or typing) while the agent is speaking stops the reply at once
and starts your turn (barge-in; with a microphone, not with `INTAKE_VOICE_INPUT_DIR`). Hands-free
(`make voice HANDS_FREE=1`, or `INTAKE_VOICE_MODE=hands_free`): the microphone opens after every
reply, the turn ends after `INTAKE_VOICE_SILENCE_S` (0.8 s) of silence, gives up after
`INTAKE_VOICE_NO_SPEECH_S` (8 s) with nothing said and still stops at `INTAKE_VOICE_MAX_RECORD_S`
(30 s); Enter stops it early. Two turns in a row without speech pause it with a hint (press Enter to
talk or type). On the web page, tick **Hands-free** (off on every visit; it needs the click before the
browser lets it listen): the microphone opens after each spoken reply and sends after 0.8 s of
silence; with nothing said in 8 s it switches the microphone off and says so.

### Live voice and interruptions

Terminal hands-free mode prints provisional Whisper transcripts while the microphone is open. The final transcription of the complete utterance drives intake. With headphones, run `INTAKE_VOICE_HEADSET=true make voice HANDS_FREE=1` to interrupt a spoken reply by talking. Headphones isolate playback from the terminal microphone. Enter still interrupts playback with speakers.

Ollama streams reply tokens during a voice conversation. Kokoro can prepare the first complete sentence while the model continues. The session plays that audio only if the sentence matches the validated reply. The web app uses echo-cancelled microphone input to detect an interruption when the browser supports it, and otherwise waits for playback to finish.

## Hosting

**Live: <https://nimbus-intake-demo.vercel.app>** (Vercel Hobby, personal scope; the page asks for a password, TASK-057).

```
browser (public/index.html + app.js)                 Vercel Python function api/index.py (FastAPI)
  chat · push-to-talk (MediaRecorder) · speech  ──►  /api/start · /api/turn · /api/end · /api/transcribe · /api/health
  synthesis · live ticket · JSON record              per request: limits (Neon) → [Turnstile on start] → token check (HMAC) → fresh SessionRunner
         ▲   token + replies + view (+ record)         (in-memory repository) → new signed token
         └──────────────────────────────────────────           │
                                                              ▼
                                         Groq (OpenAI-compatible): qwen/qwen3.8-27b (chat + summary),
                                         on a 429 → openai/gpt-oss-20b (own quota; TASK-022),
                                         whisper-large-v3-turbo (/audio/transcriptions)
```

- **Session state** travels between requests in a signed, compressed token with a one-hour lifetime. On close, the customer can download the full JSON record. Neon stores limited recall notes, request counters, and structured conversation events. Accepted human-review requests have a private queue entry linked to the event archive. The [storage details](#what-the-live-demo-stores) describe retention and what the database keeps.
- **Limits:** message ≤ 1 000 characters, audio ≤ 2 MB and ≤ 30 s (the page stops recording at
  30 s; the server checks the size before and Whisper's measured duration after), 20 customer turns
  (existing cap), and per client IP 20 conversation requests per minute plus 20 conversation starts
  per UTC day. Since TASK-033 these are counted in Neon and shared by every function instance (until
  then an in-memory sliding window per instance, which is now only the fail-open fallback); see
  [the 033 section below](running.md#rate-limit-bot-protection-and-observability-033). A daily refusal shows the midnight UTC reset and the visitor’s local time. Existing open conversations can continue. Groq also enforces a shared model quota. When it blocks an unprocessed turn, the agent asks the customer to resend the last message, gives the provider’s retry estimate when available, and offers human review.
- **Capacity:** Groq's free tier allows ~7 000 input tokens/min for `qwen/qwen3.8-27b`; one model call
  is ~1.6–2k input tokens and a turn takes 1–2 calls, so the demo comfortably serves **about one
  conversation at a time**. There is also a **daily cap of 200 000 tokens** (TPD, rolling) for the
  model: a full conversation spends ~15–20k tokens (chat turns + summary), so **about 10
  conversations a day**, shared with anything else using the same key. The provider recorded this daily limit on 2026-12-06 after a day of
  scenario runs (`tokens per day (TPD): Limit 200000, Used 199886`). Transcription has its own,
  separate quota and kept working.
- **Fallback model (TASK-022):** each Groq model has its own quota, so a 429 on `qwen/qwen3.8-27b`
  sends the call at once to `openai/gpt-oss-20b` (8 000 tokens/min, 200 000 tokens/day, 1 000
  requests/day of its own). That is **about 2x the free tier's capacity**: ~20 conversations a day
  and two at a time. A daily cap is remembered per function instance until its Retry-After, so a
  capped model isn't asked again on every request. When both models are capped, the reply explains the shared AI limit in the conversation language. gpt-oss-20b is
  the weaker interviewer (see Evaluation results), so it is the fallback, not the primary.
- **Bundle:** `pyproject.toml` + `uv.lock` without the `local` extra (Vercel installs with uv);
  `.vercelignore` keeps tests, docs, evals and data out (the `knowledge_base/` articles go in, ~11 KB);
  the function is 8.5 MB.
- **Page password (TASK-057):** every path except `/api/health`, the cron `/api/ops/expire-events`
  and the recorded-demo gallery `/demo/` with `/styles.css` (TASK-068) asks for a password (the browser's sign-in box; any user name). `proxy.py` at the repo root is
  Vercel Routing Middleware: it runs before the cache, so the static page is covered as well as the
  API. The password is the `INTAKE_PAGE_PASSWORD` environment variable, set only in the Vercel
  project; it is never in the repository. Unset or blank, the demo answers 503 instead of opening.
  Set or change it without showing it on screen:
  `read -rs PW && printf '%s' "$PW" | vercel env add INTAKE_PAGE_PASSWORD production --sensitive --scope vlad-luzias-projects; unset PW`
  (to change it, `vercel env rm INTAKE_PAGE_PASSWORD production` first), then `make deploy`.
  `make test-live` checks the 401 without a password, and loads the page when
  `INTAKE_LIVE_PASSWORD` holds it. `make web` and Docker don't use the middleware.
- **Secrets:** `INTAKE_LLM_API_KEY` and `INTAKE_SESSION_SECRET` are sensitive (encrypted) Vercel
  environment variables for Production and Preview; the key goes only into the Authorization header
  and is scrubbed from every message; `/api/health` and every response are tested not to carry
  either.

**Redeploy** (Vercel CLI logged in; the repo root is linked to project `nimbus-intake-demo`):

```bash
make deploy        # deploys the committed HEAD from a git-free export → https://nimbus-intake-demo.vercel.app
curl -s https://nimbus-intake-demo.vercel.app/api/health                                  # {"ok":true,"mode":"hosted",...}
# settings (once): INTAKE_USE_FAKES=false INTAKE_LLM_PROVIDER=openai_compatible
#   INTAKE_LLM_MODEL=qwen/qwen3.8-27b INTAKE_SUMMARY_MODEL=qwen/qwen3.8-27b INTAKE_LLM_REASONING_EFFORT=none
#   INTAKE_LLM_FALLBACK_MODEL=openai/gpt-oss-20b INTAKE_LLM_FALLBACK_REASONING_EFFORT=low   (TASK-022)
#   plain values: printf 'openai/gpt-oss-20b' | vercel env add NAME production|preview --scope vlad-luzias-projects
#   INTAKE_LLM_API_KEY / INTAKE_SESSION_SECRET via: <value> | vercel env add NAME production --sensitive
```

`make deploy` exports HEAD without `.git` on purpose: Vercel Hobby marks a deployment `BLOCKED` when the
HEAD commit's author (a GitHub merge commit) isn't a member of the Vercel scope.

Run the same thing locally: `make web` (offline Fakes, no key; the microphone then always gets
"didn't catch that"), with `INTAKE_USE_FAKES=false` for Ollama (the microphone is then heard by
the local Whisper from `make setup`, TASK-065), or with the Groq variables from the Progress row
above.

### What the live demo stores

The browser carries the working ticket, transcript and summary in a signed session token. Its JSON download includes what the customer shared. The hosted chat provider processes the conversation to answer, and the speech provider processes audio when the customer uses the microphone.

Neon stores one JSONB event record per new conversation in `intake_conversation_events`. Each turn contributes a sequence number, speaker, supported language and a spoken-input flag. Field changes include the field name, acceptance or rejection, and canonical category or urgency where applicable. The record also includes completion status and whether a summary or related ticket exists. A keyed digest identifies the conversation. The archive excludes message text, names, email addresses, order and ticket numbers, descriptions, summaries, model prompts, error messages, audio and raw speech transcripts.

For example, the event below records that the customer supplied an accepted order number on turn one. The operational history can count that success without storing the number.

```json
{"turn": 1, "field": "order_number", "accepted": true, "reason_code": null, "category": null, "urgency": null}
```

Each archive row expires **90 days after the conversation starts**. A daily Vercel Cron job deletes expired rows at the next cleanup. The authenticated maintenance route is `GET /api/ops/expire-events`. To enable this in another deployment, set `INTAKE_EVENT_ARCHIVE=postgres`, `DATABASE_URL`, `INTAKE_SESSION_SECRET`, and `CRON_SECRET`. Existing browser-only sessions keep their original storage behavior. The local terminal continues to write the full JSON record to its configured directory.

### Memory across sessions on the web (023, 024): Neon Postgres

The live demo remembers returning customers in **Neon Postgres** through the Vercel integration, in the
personal scope `vlad-luzias-projects` (`INTAKE_MEMORY=postgres`; `/api/health` → `"memory":"postgres"`).
The page header says: "To recognise returning customers, a short ticket note (ticket number, date,
kind of problem; not the conversation) is kept for 30 days…".

- **Table** `intake_memory_notes (key, conversation_id, closed_at, note jsonb)`, created on first use:
  one row per HMAC-hashed order number / email and conversation; a write upserts, then deletes that
  key's notes beyond 5 or older than 30 days, in one transaction. No order number, email, name or
  transcript is stored.
- **Connection**: `DATABASE_URL` (set by the Neon integration; `POSTGRES_URL` also read), psycopg 3, a
  short connection per call with no prepared statements (works with Neon's pooler), 5 s timeout (a
  free-tier database that slept wakes in about a second). Key secret: `INTAKE_MEMORY_SECRET` (sensitive,
  production + preview).
- **Set up once** (done 2026-12-06): the owner accepted the Neon terms and created the database in the
  dashboard (Storage → Neon → Free → connect `nimbus-intake-demo`); then
  `printf postgres | vercel env add INTAKE_MEMORY production`, `openssl rand -hex 32 | vercel env add
  INTAKE_MEMORY_SECRET production --sensitive`, `make deploy`. Off again: `vercel env rm INTAKE_MEMORY
  production` + `make deploy`.
- **Try it**: finish a conversation with an order number and email; start a new one and give the same
  order number → the reply names the earlier ticket and its kind of problem; give the same email too →
  it also says what that ticket was about.
- **Failures**: no `DATABASE_URL` or secret → the demo is unavailable and `/api/health` names the
  variable; a database that is down or slow only costs the recall (`errors[]` `memory_unavailable`).
- Locally: `make test-postgres` runs the store's tests against a throwaway Postgres in Docker. Upstash
  Redis (`INTAKE_MEMORY=upstash`, TASK-023) is still supported.

### Rate limit, bot protection and observability (033)

All three use the same Neon database as memory (`DATABASE_URL`), each in its own table created on
first use, and each **fails open**: a database or Turnstile outage costs the protection or the count,
never the conversation.

**New environment variables** (all optional; the defaults keep today's behaviour):

| Variable | Default | What it does |
|---|---|---|
| `INTAKE_RATE_LIMIT_STORE` | `memory` | `postgres`: count the per-client limits in Neon (table `intake_rate_limits`), shared by every instance |
| `INTAKE_WEB_REQUESTS_PER_MINUTE` | `20` | conversation requests (start, turn, end, transcribe, stats) per client IP per minute |
| `INTAKE_WEB_STARTS_PER_DAY` | `20` | conversation starts per client IP per UTC day |
| `INTAKE_RATE_LIMIT_SECRET` | the session secret | HMAC key of the hashed client IPs (sensitive) |
| `INTAKE_RATE_LIMIT_TIMEOUT_S` | `1.5` | a limit check or stats write slower than this fails open |
| `INTAKE_TURNSTILE_SITE_KEY` / `INTAKE_TURNSTILE_SECRET` | unset | both set: Cloudflare Turnstile on conversation starts; one alone → `/api/health` 503 naming both |
| `INTAKE_TURNSTILE_TIMEOUT_S` | `3` | siteverify slower than this = Turnstile down → the start goes on |
| `INTAKE_STATS` | `off` | `postgres`: daily aggregate counters in Neon (table `intake_stats_daily`), shown at `/api/stats` and `/stats.html` |
| `INTAKE_LOG_FORMAT` | `text` | `json`: one JSON object per log line (for Vercel's log view) |
| `SENTRY_DSN` | unset | set: errors go to Sentry, scrubbed (also read: `INTAKE_SENTRY_DSN`; environment from `SENTRY_ENVIRONMENT` or `VERCEL_ENV`) |

`/api/health` shows `"rate_limit"`, `"stats"` and the public `"turnstile_site_key"` (never a secret).

- **Rate limit:** fixed one-minute and one-day windows; the key is `HMAC-SHA256(secret, client IP)`
  plus the window, so the table never holds an address. One statement per request prunes expired
  windows and upserts the counters (`INSERT … ON CONFLICT DO UPDATE … RETURNING count`), so
  concurrent requests on different instances never lose a count. Over a limit: HTTP 429, the
  existing line "You're sending messages very fast…" and `Retry-After` = seconds to the window's end
  (for the daily cap, to midnight UTC).
- **Turnstile:** the page renders the widget only when `/api/health` hands it a site key and sends its
  token with `/api/start`; the server verifies it at Cloudflare's siteverify (the client IP is not
  sent). Turns, end and transcribe need no token.
- **Stats:** per UTC day: conversations started and finished by status, customer turns, `errors[]` by
  stage and kind, model fallbacks, rate-limited requests, recall hits, every refusal by API error
  code, and fail-open events. Written in one upsert at the end of each request; `GET /api/stats`
  returns the last 14 days (cached by the CDN for 60 s). Metric names come from code (statuses,
  error kinds, API error codes), never from what a customer typed.
- **Added latency** (measured locally against Docker Postgres 17 on macOS, a new connection per call
  as on Vercel, `uv run python scripts/measure_ops_latency.py <url>`, two runs):

  | Per request | p50 | p95 |
  |---|---|---|
  | rate-limit check of a start (2 counters, N=200) | 6.7–9.4 ms | 11.8 ms |
  | stats write of a turn (3 metrics, N=200) | 7.0–7.7 ms | 9.0–13.7 ms |
  | both | 14.5–17.5 ms | 18.4–24.5 ms |
  | whole offline `/api/turn`, in-memory → Postgres stores (N=100) | 2.6–3.3 → 18.7–27.1 ms | 5.3–8.6 → 34.8–36.9 ms |

  Against Neon each call also pays the connection's network round trips (TCP + TLS + auth), so
  expect more than these local numbers; it stays small next to a model call (1–3 s). A database
  that slept takes about a second to wake: that first check can pass the 1.5 s timeout and fail open.

**Reading the logs on Vercel.** `vercel logs nimbus-intake-demo.vercel.app` streams the function's
logs (also: dashboard → project → Logs, filter by `intake_agent.web.requests` or a request id). With
`INTAKE_LOG_FORMAT=json` every line is one JSON object; the request summary looks like:

```json
{"time": "2026-12-06T22:50:43.708+00:00", "level": "INFO", "logger": "intake_agent.web.requests",
 "message": "POST /api/turn 200 812 ms", "request_id": "80cb504cd02d48ad911004c3ea82fb2a",
 "method": "POST", "route": "/api/turn", "status": 200, "duration_ms": 812,
 "conversation_id": "bc1174a3a85d4255b899ca44b7f613a9", "model": "groq:qwen/qwen3.8-27b",
 "fallback_used": false, "error": null, "error_kinds": []}
```

| Field | Meaning |
|---|---|
| `request_id` | random per request; also the `X-Request-ID` response header and on every other log line of that request (and on a Sentry event's breadcrumbs) |
| `route`, `method`, `status`, `duration_ms` | the API path, HTTP method, response status and time spent in the function |
| `conversation_id` | the record's random id (same as in the downloaded JSON); null for health, stats and refusals before a conversation is known |
| `model` | the chat model that answered; the fallback's id when it took the turn |
| `fallback_used` | the fallback model answered at least one call of this request (TASK-022) |
| `error` | the API error code when the request was refused (`too_many_requests`, `bot_check_failed`, `invalid_session`, `internal`, …), else null |
| `error_kinds` | `errors[]` entries this request added, as `stage/kind` (e.g. `llm/rate_limited`, `memory/memory_unavailable`) |

The summary line is logged at INFO even when `INTAKE_LOG_LEVEL=WARNING`; nothing at INFO carries
message text, order numbers, emails or the client IP (the same rule as `errors[]`: kinds, not text).

**Owner steps** (not done by this task; no account or key was created):

- *Production settings* (exact commands in the TASK-033 report; values that are secrets via
  `--sensitive`): `INTAKE_RATE_LIMIT_STORE=postgres`, `INTAKE_STATS=postgres`,
  `INTAKE_LOG_FORMAT=json`, `INTAKE_RATE_LIMIT_SECRET=$(openssl rand -hex 32)`, then `make deploy`;
  check `/api/health` shows `"rate_limit":"postgres","stats":"postgres"` and `/stats.html` fills in.
- *Turnstile* (optional): Cloudflare dashboard → Turnstile → Add widget → hostname
  `nimbus-intake-demo.vercel.app`, mode *Managed* → copy the site key and secret →
  `printf '<site key>' | vercel env add INTAKE_TURNSTILE_SITE_KEY production` and
  `printf '<secret>' | vercel env add INTAKE_TURNSTILE_SECRET production --sensitive` → `make deploy`.
  The page then shows the widget under the chat; off again: remove both and redeploy.
- *Sentry* (optional): sentry.io → create a Python (FastAPI) project → copy its DSN →
  `printf '<dsn>' | vercel env add SENTRY_DSN production --sensitive` → `make deploy`. Check by
  looking for the "error reporting to Sentry is on" log line after the next cold start. The SDK sends
  events from a background thread, so an unreachable Sentry never delays a request.


### Resume an unfinished ticket

When the agent recognizes an unfinished case, it asks whether to continue. Confirming restores the saved category and urgency where the new ticket still lacks them. The 30-day recall note contains only limited details. To restore all fields, choose **Resume from JSON** and select your downloaded unfinished record. The browser sends the draft fields and language. The server validates the values and asks for the next missing detail or reads back a complete draft for fresh confirmation. The terminal accepts the same file with `uv run python -m intake_agent --resume path/to/record.json`, including with `--voice`.


### Human review

Ask to speak to a human, or accept the offer after expressing frustration. With the Neon event archive enabled, the response includes a review reference. Each request appears once in the private operator queue. A reviewer can list and resolve requests with database access:

```bash
uv run python -m intake_agent.web.review_queue list
uv run python -m intake_agent.web.review_queue resolve REV-0123456789ABCDEF
```

Set `DATABASE_URL` to an operator connection. The queue contains the reference, timestamp, category and urgency. Resolved requests disappear from the pending list. The event archive’s existing 90-day expiry also removes its review entry. The fictional demo has no staffed live chat or outbound callback channel. A local session writes the request into the customer’s own record.
