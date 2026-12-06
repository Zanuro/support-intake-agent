# Live-site walkthrough video on /demo/

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
A browser recording of the live site, added to the `/demo/` page's walkthrough slot, so the video
deliverable also shows the hosted web demo and memory across sessions.

## Acceptance criteria
- [x] Recorded on https://nimbus-intake-demo.vercel.app (hosted model, Neon memory), nothing edited: invalid order number, KB answer with "Sources:", correction after the read-back, ticket filed; returning customer recalled (issue line, email matched) and linked (`related_ticket_ids`)
- [x] `public/demo/web-walkthrough.mp4` committed (≤ the demo video size cap); the slot is sized 1280×800 and says what the video shows (page template + generated page)
- [x] Failing-first test in `tests/unit/test_demo_records.py`
- [x] README Demo + Progress; `make check && make test` and `make docker-test` green
