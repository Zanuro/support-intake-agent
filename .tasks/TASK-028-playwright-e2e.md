# Browser end-to-end tests of the web demo (Playwright)

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The owner asked for Playwright tests of the web demo's paths, cases and edge cases, with the error
cases handled properly. A browser suite drives the real page (`public/`) against the real API
(`src/intake_agent/web/`) served by uvicorn as `make web` serves it, offline Fakes only. Every
defect it finds is fixed test-first.

## Acceptance criteria
- [x] `pytest-playwright` dev dependency; Chromium installed by `make test-e2e`; tests in `tests/e2e/`, marker `e2e`, deselected by default so `make test` / `make docker-test` stay hermetic
- [x] Session fixtures start uvicorn subprocesses on free ports (offline Fakes, test session secret, developer `INTAKE_*` variables dropped), wait for `/api/health`, stop them at the end; after each test no traceback in the server log and no uncaught page error
- [x] Text paths: happy path + JSON download, invalid order number, correction after the read-back, off-topic, markup as text, empty / blank, the 1 000-character limit (box and API), Spanish (read-back, goodbye, speech `lang`), knowledge-base "Sources:", goodbye / End conversation, New conversation reset, Enter spam / double-click, phone viewport, no console errors
- [x] Voice: hold-to-talk and tap-to-talk with Chromium's fake microphone (real WebM upload), nothing heard, unsure words, microphone denied, upload lost
- [x] Errors: broken hosted config and an invalid setting (banner), 500, platform error page, non-JSON success, lost connection, answer lost after the turn ran, slow answer, real 429, tampered token, failed start
- [x] Memory across two web conversations with `INTAKE_MEMORY=files`
- [x] `live` marker: page load + `/api/health` on the deployed demo, turns blocked (`make test-live`)
- [x] Defects found fixed test-first: invalid environment variable crashed the API at import; a failed turn lost the message; a non-JSON success answer threw in the page; no focus after (re)start; `make web` crashed on an invalid setting
- [x] README: Progress row, Error handling rows, Key design decision, Setup; architecture note
- [x] `make check && make test` green locally **and** `make docker-test` green; `make test-e2e` green

## Testing approach
The browser test is the failing test for page-only defects (there is no JS unit lane); server-side
defects got a failing unit test in `tests/unit/test_web_composition.py` first. Faults the offline
server can't produce are injected with `page.route`; everything else is real.
