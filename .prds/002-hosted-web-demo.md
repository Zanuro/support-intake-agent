# PRD 002 — Public web demo on Vercel (hosted open model) + recorded demo

- Status: **ready for tasks** — owner decisions 2026-12-06: live chat on a public `*.vercel.app` URL
  (personal Hobby scope), backed by a **hosted open-weight model** (Groq free tier); the local stack
  (Ollama + faster-whisper + Kokoro) stays the default for `make chat` / `make voice`.
- Builds on PRD 001 (all of it shipped). Does not add bonus features.

## Problem Statement

The case asks for a demo of the bot's capabilities. PRD 001 runs only on a machine with Ollama and
~6 GB of models, so a reviewer can't try it from a link, and there is no recorded demo yet.

## Solution

1. **Hosted chat model adapter.** A second `ChatModel` adapter for any OpenAI-compatible endpoint
   (default Groq, model `qwen/qwen3.8-27b`, thinking off), chosen by settings. Same port, same
   tool loop, same validation and confirmation gate: only the model moves.
2. **Step-wise, stateless session.** The session loop is split into `start` / `step` so one HTTP
   request = one customer turn. The record + intake state travel between requests as an HMAC-signed,
   compressed token (no database): the browser can't change the ticket or the state without the
   server's secret.
3. **Web API + page on Vercel.** A FastAPI app (Vercel Python function): `POST /api/start`,
   `POST /api/turn`, `POST /api/transcribe` (Groq Whisper `whisper-large-v3-turbo` behind the
   `SpeechToText` port). A static page: chat, push-to-talk mic, replies spoken by the browser's
   speech synthesis, a live ticket panel (draft, missing fields, status) and the final JSON record
   (summary included) to view and download.
4. **Recorded demo.** Three real conversations on the local stack (voice, file-driven): happy path;
   invalid order number + correction after the read-back; a frustrated customer trying a prompt
   injection. Customer lines spoken by macOS `say`, agent replies by Kokoro, turned into one MP4 with
   captions, plus the saved records. Published on the same site (`/demo`) and linked from the README.

## User stories

1. As a reviewer, I open a public link and hold a full intake conversation by text, without installing anything.
2. As a reviewer, I press the mic button, speak, and see my words transcribed and the reply spoken.
3. As a reviewer, I see the ticket fill in as I talk (accepted values, what is still missing, status).
4. As a reviewer, at the end I can view and download the conversation's JSON record with its summary.
5. As a reviewer, I watch a short video of three sample conversations on the local open-source stack.
6. As the owner, my API key is never exposed to the browser or committed; abuse is bounded.
7. As a customer, if the hosted model is busy or down, I get a short apology, not an error page.

## Implementation contract

1. Only the composition root knows which `ChatModel` adapter runs; the agent, state machine, tools and
   prompts are unchanged by this PRD.
2. The hosted adapter maps every vendor failure to the existing `ChatModelError` kinds, plus
   `rate_limited` (HTTP 429, with retry-after) — never a raw `httpx` exception past the adapter.
3. A session token is verified (HMAC-SHA256, constant-time compare) before anything in it is used; a
   bad, expired (> 1 h) or oversized token is a 400 with a customer line, never a 500.
4. Requests are bounded: message ≤ 1 000 chars, audio ≤ 30 s / 2 MB, 20 customer turns (existing cap),
   a per-IP soft limit per minute; secrets only from env (`INTAKE_LLM_API_KEY`, `INTAKE_SESSION_SECRET`).
5. The deployed bundle installs no local-model packages (faster-whisper, kokoro-onnx, sounddevice move
   to an optional `local` extra that `make setup` and Docker install).
6. No raw customer text or keys in logs at info level (PRD 001 rule stands).

## Error matrix (additions)

| Failure | Customer sees | Record / response |
|---|---|---|
| Hosted model 429 | "Sorry, I'm getting a lot of requests right now, please try again in a moment." | `errors[]` llm `rate_limited`; turn still saved in the token |
| Hosted model 401/403 at startup | page shows "demo temporarily unavailable" | health check fails, logged without the key |
| Hosted model timeout / 5xx / bad JSON | existing apology + retry once | existing kinds |
| Bad / tampered / expired token | "This conversation expired, please start a new one." | 400 `invalid_session` |
| Too long message / audio | "That message is too long…" | 413 / 400, nothing stored |
| Transcription fails / empty | "Sorry, I didn't catch that…" (same as voice) | `errors[]` stt kind |

## ADR notes

- **H. Hosted inference for the public demo only.** Groq free tier, open-weight models, OpenAI-compatible
  API (one adapter covers Groq, OpenRouter, vLLM, LM Studio, Ollama's `/v1`). Local stays default. Ready.
- **I. Stateless turns with a signed token** instead of a database: no extra service, fits serverless,
  tamper-evident. Records are returned to the browser, not stored server-side (demo scope). Ready.
- **J. Browser speech synthesis for TTS on the web** (free, no tokens), Groq Whisper for STT (works in
  every browser, same model family as local). Ready.

## Slices

- TASK-013 Hosted chat model adapter (OpenAI-compatible) + settings + scenarios on Groq
- TASK-014 Step-wise session + signed session token
- TASK-015 Web API, page, deps split, Vercel deploy
- TASK-016 Recorded demo (video + records) published on the site
