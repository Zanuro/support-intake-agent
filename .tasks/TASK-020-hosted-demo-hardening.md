# Hosted demo hardening: busy quota ≠ outage, reliable deploy

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Two findings from TASK-015: (1) rate-limited turns counted as model failures, so three 429s in a row closed a good conversation `failed`; (2) `vercel deploy` from the repo went `BLOCKED` (Hobby: the HEAD merge commit's author isn't a member of the Vercel scope).

## Acceptance criteria
- [x] `TurnOutcome.model_busy` for `RateLimitedError`; `IntakeState.end_turn(model_busy=True)` keeps `model_failures` unchanged and doesn't count a re-ask (failing-first state + session tests)
- [x] `make deploy` → `scripts/deploy.sh`: git-free export of HEAD + `.vercel/project.json`, labelled exit 2 when not linked / no CLI, note when the tree is dirty
- [x] Deployed with it; live conversation reached `complete`
- [x] README Progress, Key design decisions, Error handling, Hosting updated
- [x] `make check && make test` and `make docker-test` green

## Blocked by
- [x] TASK-015
