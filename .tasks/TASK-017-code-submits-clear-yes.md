# Code submits on a plain yes to the read-back

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
TASK-013 measured on Groq: 3 of 4 scenario misses were the model not calling `submit_ticket` after "Yes, correct." to the read-back. Code already decides the clear yes (ADR-A), so when the customer's turn is a short clear yes (≤ 6 words, no doubt words) answering code's read-back of the current ticket, code submits without a model call. Longer answers ("yes, and my email is…") still go to the model.

## Acceptance criteria
- [x] `is_plain_yes` (short clear yes) with tests for short/long/doubtful answers
- [x] `IntakeState.confirmed_by_reply` true only for a plain yes that answers a fresh read-back of the current draft
- [x] Session closes `complete` on "Yes, correct." with no model call on that turn (Fake with nothing scripted for it)
- [x] Error handling unchanged: `submit()` keeps its checks; no new failure paths
- [x] README Progress + Key design decisions updated
- [x] `make check && make test` green; `make docker-test` green

## Blocked by
- [x] TASK-012
