# Recorded demo: video + records on the site

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Produce the demo deliverable on the local open-source stack: three conversations through `make voice` in file-driven mode (`INTAKE_VOICE_INPUT_DIR` customer clips from macOS `say`, `INTAKE_VOICE_OUTPUT_DIR` Kokoro replies): (1) happy path; (2) invalid order number then valid, plus a correction after the read-back; (3) a frustrated customer who tries a prompt injection, still filed correctly. A script (`scripts/make_demo.py` or a Make target) stitches customer + agent audio in turn order into one MP4 with captions (speaker + text per turn, via ffmpeg), and copies the three JSON records. Published at `/demo` on the Vercel site (video + transcripts + records) and linked from README → Demo.

## Acceptance criteria
- [x] `make demo` (or documented script) regenerates the clips, conversations, MP4 and records end to end; missing `say` / ffmpeg / Ollama → labelled message, exit 2
- [x] The three records are `complete` (or the intended status), validate against schema v1, and show the expected field events (rejection, correction, injection ignored)
- [x] MP4 ≤ 4 min, captions readable, audio in turn order; committed size kept small (or served from the site only, not git, if > 10 MB)
- [x] `/demo` page on the deployed site plays the video and links each record; README → Demo links it
- [x] Unit tests for the pure parts of the script (turn ordering, caption timing) written first
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [x] `make check && make test` green locally **and** `make docker-test` green
- [x] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: vendors behind ports with Fakes / `httpx.MockTransport`; real calls only in the `integration` marker, skipped with a label when the key is absent.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-015

## Outcome
Built as briefed by the main session: three conversations (happy path; invalid order number +
correction after the read-back; Spanish + knowledge-base question) instead of the injection one in
"What to build" — the injection conversation was recorded (passed on its first attempt) but pushed
the video to 5.4 min, and a prompt-injection sample already exists in `docs/samples/`. Captions are
PNG frames drawn with Pillow (this ffmpeg has no drawtext/libass), timed from the WAV lengths.
