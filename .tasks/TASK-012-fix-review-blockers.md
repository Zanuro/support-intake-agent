# Fix review blockers found by the regression check

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Fix the two Blocking defects the TASK-011 review walk found (PRD § Implementation Contract 4, 5, 7), plus the integration-lane flake it hit.

1. **Ctrl-C during the confirmed closing line** (`session.py` cancel path): when the conversation is already closed `complete`/`confirmed` and the customer interrupts while the closing line (spelled ticket id) is being spoken/printed, the cancel handler re-closes from the old state → record stored `abandoned`/`input_ended` while holding the ticket id, and the customer is told "not submitted". A decided close must be kept (as the closed-output path already does).
2. **Correction answered only in prose while confirming** (`intake_state.submit` / confirmation gate): read-back says high → customer "Actually please make it medium urgency" → model replies "changed to medium" with no tool call → customer "great, thanks" → ticket submitted `complete` with **high**. A yes must only count when code's read-back of the current draft was the agent turn immediately before it; any customer turn that is not a clear yes after a read-back invalidates the confirmation until code reads back again.
3. **Integration flake** `invalid_then_valid_order_number` (text): the model sometimes stores category + urgency but not the description from the same message ("My hiking boots came in the wrong size, so it's a wrong item. Medium urgency."), then the scripted lines run out → `abandoned`. Investigate: if a small deterministic improvement helps (e.g. the state brief / nudge explicitly asking the model to save every field the customer gave in that message, or re-asking only what is missing), make it test-first; if it is purely model behaviour, make the scenario spec isolate its intent (invalid → valid order number) without hiding the miss, and record the miss rate as a known issue.

## Acceptance criteria
- [ ] Ctrl-C (or channel close) during the confirmed closing line keeps status `complete`, `close_reason` `confirmed` and the ticket id; the customer is never told "not submitted" for a submitted ticket (unit test reproducing the TASK-011 scenario with Fakes, red first)
- [ ] A prose-only "correction" after the read-back followed by "thanks"/"yes" never submits the stale value: the ticket is not submitted until code reads back the current draft and the customer's very next turn is a clear yes (unit test reproducing the TASK-011 scenario, red first)
- [ ] A real correction via `update_ticket` after read-back still leads to a fresh read-back and a successful confirm (regression)
- [ ] `invalid_then_valid_order_number` passes `make scenarios N=5 CHANNEL=text` at ≥ 4/5, or the scenario is re-specified to isolate its intent and the description-miss rate is documented as a known issue in the README
- [ ] Follow ready architecture decision note `ADR-A: Conversation control`: closing/confirmation rules stay in code (`IntakeState`), not in the prompt.
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale; remove the two items from **Known issues** once fixed
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md` per the bounded boy-scout rule (`AGENTS.md` § Code Standards)
- [ ] `make check && make test` green locally **and** `make docker-test` green; `make test-integration` green
- [ ] Diff conforms to `.agents/docs/review.md` (the PR review rubric)

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Reproduce each defect exactly as the TASK-011 report describes before fixing it.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`) and shape modules with `python-design-patterns` first.

## Blocked by
- [x] TASK-010

## User stories addressed
- User story #10 (read back before filing), #6 (corrections), #24 (saved correctly even if something fails), #26 (only validated values)
