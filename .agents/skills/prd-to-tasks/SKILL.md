---
name: prd-to-tasks
description: Break a local PRD into thin vertical-slice task files in `.tasks/`, confirm the slice plan with the user, and create independently grabbable Markdown tasks with dependencies and acceptance criteria.
---

# PRD to Local Tasks

Break a PRD into independently-grabbable Markdown task files using vertical slices (tracer bullets).

## Process

### 1. Locate the PRD
Identify the local PRD file path. Read and internalize the full PRD content.

### 1b. Gate Architecture Decision Notes
Before exploring implementation slices, scan the parent PRD for `## Architecture Decision Notes`. If the section is absent, continue normally. If it is present, parse each note title plus its `Status`, `Archive action`, `Decision`, `Context`, `Consequences`, `Confirmation`, and `Missing info` fields.

If any note has `Status: unresolved`, stop before drafting or creating implementation tasks. Ask the developer for the exact missing decision named in `Missing info`, and do not write `.tasks/` files until the PRD is updated so every architecture decision note is either `ready` or intentionally removed.

For each `Status: ready` note, carry the decision into task planning. Any implementation slice whose behavior, module boundary, API contract, data model, runtime verification, dependency choice, or durable process rule is constrained by the note must include an acceptance criterion requiring the implementation to follow that decision and its captured rationale or confirmation evidence. Do not create a standalone ADR-writing task by default; ADR creation remains the archive workflow responsibility after shipped work is confirmed.

When adding architecture-decision criteria, preserve the standing acceptance criteria on every generated task: error handling for the slice, README Progress + Key design decisions update, and `.agents/docs/review.md`.

### 2. Explore the codebase
Read the key modules and integration layers referenced in the PRD. Identify:
- The distinct integration layers (e.g. data models, domain logic, external-service adapters, storage, entry points (CLI / HTTP / UI), tests, config)
- Existing patterns for similar features
- Natural seams where work can be parallelized

### 3. Draft vertical slices
Break the PRD into **tracer bullet** tasks. Each task is a thin vertical slice that cuts through ALL integration layers end-to-end.

<vertical-slice-rules>
- Each slice delivers a narrow but COMPLETE path through every layer (models, domain, adapters, storage, entry point, tests)
- A completed slice is demoable or verifiable on its own
- Prefer many thin slices over few thick ones
- The first slice should be the simplest possible end-to-end path (the "hello world" tracer bullet)
- Later slices add breadth: edge cases, additional user stories, polish
- Every slice has concrete success criteria before execution starts
- Acceptance criteria should encode business intent, not implementation mechanics
- Ready architecture decision notes become acceptance criteria on every slice they constrain; include the note title, decision, rationale, and confirmation evidence needed to verify compliance
- Do not add a standalone ADR-writing slice by default; archive owns ADR creation for shipped decisions
- If local patterns conflict, task text should name the convention to follow rather than blending patterns
</vertical-slice-rules>

### 4. Quiz the user
Present the proposed breakdown as a numbered list. For each slice, show:
- **Title**: short descriptive name
- **Layers touched**: which integration layers this slice cuts through
- **Blocked by**: which other slices (if any) must complete first
- **User stories covered**: which user stories from the PRD this addresses

Ask the user:
- Does the granularity feel right? (too coarse / too fine)
- Are the dependency relationships correct?
- Should any slices be merged or split further?
- Is the ordering right for the first tracer bullet?
- Are there any slices missing?

Iterate until the user approves the breakdown.

### 5. Create the local task files
For each approved slice, create a Markdown file in `/.tasks/`. Use the naming convention `TASK-XXX-short-title.md`.

<task-template>
# [Title]

## Parent PRD
[Relative Path to PRD]

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
A concise description of this vertical slice. Describe the end-to-end behavior, not layer-by-layer implementation. Reference specific sections of the parent PRD.

## Acceptance criteria
- [ ] Business outcome the user or downstream system needs
- [ ] Deterministic evidence that proves the outcome works
- [ ] Follow ready architecture decision note `[Decision title]`: [decision plus captured rationale/confirmation evidence] (include only when a ready note constrains this task)
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md` per the bounded boy-scout rule (`AGENTS.md` § Code Standards)
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] Diff conforms to `.agents/docs/review.md` (the PR review rubric)

## Testing approach
- Write tests before implementation (red-green-refactor).
- Tests should fail for the business intent in the acceptance criteria, not for incidental implementation shape.
- Use deterministic tools for deterministic checks: file search, tests, typecheck, running the entry point, and inspecting persisted output as applicable.
- If a `tdd` skill is available, follow it. Otherwise, apply standard TDD practices inline.

## Blocked by
- [ ] TASK-XXX.md (or "None")

## User stories addressed
- User story #X
</task-template>

After creating all files, print a summary table. When step 5b appends a broad-check task (multi-slice PRDs), include it as the final row:


| ID | Title | Blocked by | Status |
|---|-------|-----------|--------|
| 001 | Basic widget creation | None | Ready |
| 002 | Widget listing | 001 | Blocked |
| 003 | Broad regression check | 001, 002 | Blocked |

### 5b. Append the broad-check task

After step 5 finishes writing slice task files, append one final regression task to `.tasks/` that gates the entire PRD on a full-suite run plus cross-slice runtime verification.

**Single-task short-circuit.** If step 5 produced exactly one slice task, **skip the append** and print:

> single-task PRD; broad-check is implicit

Why: `/next-task` already runs the full gate (`make check && make test`) at every task close, so a single-task PRD has nothing left to consolidate. Appending a second task would force two suite runs where one suffices. This short-circuit is intentional — do not treat the missing append as a bug.

**Otherwise**, write `.tasks/TASK-{N}-broad-regression-check.md` (where `{N}` is the next sequential ID after the slice tasks) with this template, filling in the bracketed fields:

<broad-check-template>
# Broad regression check for [PRD title]

## Parent PRD
[Relative path to PRD]

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Final regression gate for the PRD. No new code. Run the full gate plus the cross-slice verification layers for every behavior the PRD touched, end to end through the real entry point.

## Acceptance criteria
- [ ] `make check` passes clean (format + lint + typecheck, zero new ruff/ty warnings vs the PRD's base commit `[base-commit-sha]`).
- [ ] `make test` passes (full hermetic unit lane).
- [ ] `make test-integration` passes when the PRD touched an external-service adapter and credentials are available; otherwise a labelled skip.
- [ ] Runtime verification passes for every scenario the PRD touched:
  - [ ] [scenario name] — run through the real entry point; output read as a developer; values match what the scenario requires.
  - [ ] (repeat per scenario)
- [ ] Storage verification (if the PRD persists data): the persisted output validates against its schema and holds the expected values.
- [ ] Walk `.agents/docs/review.md` against `git diff [base-commit-sha]..HEAD`; either zero items would be Blocking under that rubric, or any deferred items are listed in the closing commit body with a one-line reason.
- [ ] `Verified:` block in the closing commit lists the gate result + every scenario's evidence consolidated in one place.
- [ ] Any skipped verification layer is named with an accepted skip reason from `.agents/docs/task-verification-playbook.md`.

## Testing approach
No new tests. This task runs existing tests and existing verification rituals — see `.agents/docs/task-verification-playbook.md` for the layer-by-layer protocol.

## Blocked by
- [ ] TASK-{slice-1-id}
- [ ] TASK-{slice-2-id}
- [ ] (every other task ID generated in this `/prd-to-tasks` invocation)

## User stories addressed
- User story #X (the consolidated-regression-gate story from the PRD)
</broad-check-template>

**Auto-fill rules:**
- `Blocked by` lists every sibling task ID created in step 5 of this same invocation, in numeric order. Existing in-flight `.tasks/` files from earlier invocations are not added — this change is forward-only.
- The scenario checklist is generated from the PRD's user stories and testing decisions: one checkbox per user-facing scenario (happy path, invalid input, failure of a dependency, ...). If the PRD touches no runtime behavior, replace this criterion with a labelled skip ("no runtime behavior changed").
- `[base-commit-sha]` is the merge base of the current branch against `main` at the moment `/prd-to-tasks` runs (`git merge-base HEAD main`).

### 6. Execution instructions
After creating all files and printing the summary table, print:

> **Next steps:**
> 1. End this session (planning context is noisy for implementation)
> 2. **Hands-off:** `make run-tasks` (runs all tasks, each in fresh context)
> 3. **One at a time:** new session → `/next-task`
>
> One task per session prevents context degradation. See `.agents/docs/task-execution-protocol.md`.
