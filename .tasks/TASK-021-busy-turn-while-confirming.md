# A rate-limited or failed answer to the read-back gets the apology, not another read-back

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Found while recording the web walkthrough: Groq's daily token cap hit on the customer's correction after the read-back ("No, the urgency should be medium."). The turn was rate limited, but because any non-yes answer to the read-back makes code read the ticket back again (TASK-012), the apology was replaced by the unchanged read-back — the customer saw their correction "ignored". A turn the model couldn't process (busy or down) now keeps the read-back standing: the customer gets the apology and their next message (the correction again, or a yes) answers the read-back.

## Acceptance criteria
- [x] State: after a busy/failed turn answering the read-back, `needs_read_back` is false and a plain yes next turn confirms (failing-first, parametrised busy/failed)
- [x] Session: rate-limited correction → apology; resent correction → applied and read back; yes → complete with the new value (failing-first)
- [x] Error handling: no new failure paths; the 429 still lands in `errors[]` as `rate_limited`
- [x] README Progress, Key design decisions, Error handling updated
- [x] `make check && make test` and `make docker-test` green

## Blocked by
- [x] TASK-020
