# Web API, page and Vercel deploy

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [x] Todo
- [ ] In Progress
- [ ] Done

## What to build
FastAPI app `api/index.py` (Vercel Python function) using the factory with the hosted adapter: `POST /api/start`, `POST /api/turn` ({token, text}), `POST /api/transcribe` (audio blob → Groq Whisper via a new `SpeechToText` adapter on the OpenAI-compatible `/audio/transcriptions` endpoint → text, then the client sends it as a turn), `GET /api/health`. Static page `public/index.html` (+ small JS/CSS): chat, push-to-talk mic (MediaRecorder), replies spoken with `speechSynthesis` (toggle), live ticket panel from the response (draft, missing, status, close reason), final record viewer + download. Move faster-whisper, kokoro-onnx, sounddevice (and numpy if only they need it) to an optional `local` extra; `make setup`, Dockerfile and docs install it. `vercel.json` as needed. Deploy to the personal Hobby scope (`vlad-luzias-projects`), production URL public; env vars set encrypted in Vercel.

## Acceptance criteria
- [ ] API tests with FastAPI's TestClient and Fakes: start → turns → close returns the record; token round trip; every error-matrix row in PRD 002 (bad token 400, message > 1 000 chars 413, audio too large, rate-limited model line, transcription empty/fail line, per-IP soft limit 429) has a failing-first test
- [ ] Responses never contain the API key or secret; logs carry no customer text at info level
- [ ] The Groq Whisper STT adapter maps vendor errors to the `SpeechError` kinds (MockTransport tests); integration test skipped without a key
- [ ] `uv sync` without the `local` extra imports and serves the API (the web path never imports faster_whisper / kokoro_onnx / sounddevice); with the extra, `make chat` / `make voice` work as before; Docker gate green
- [ ] Page works on desktop and phone width; mic permission denied → message suggests typing; works without speech synthesis
- [ ] Deployed: production `*.vercel.app` URL answers `/api/health` and holds a full conversation to `complete` (text) and one voice turn; URL in README (top + Hosting section) with how to redeploy
- [ ] Follow ADR-H/I/J (PRD 002)
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [ ] `make check && make test` green locally **and** `make docker-test` green
- [ ] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: vendors behind ports with Fakes / `httpx.MockTransport`; real calls only in the `integration` marker, skipped with a label when the key is absent.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [ ] TASK-013
- [ ] TASK-014
