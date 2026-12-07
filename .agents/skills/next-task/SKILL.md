---
name: next-task
description: Execute the next unblocked task from .tasks/. Use when user wants to pick up the next task, continue task-based work, run the next vertical slice, or execute tasks one at a time.
---

# Next Task

Execute the next unblocked task from `.tasks/` in a fresh context.

## Process

### 1. Find the next task

Run `make next-task`. This prints the task file path, title, parent PRD, and acceptance criteria count.

If all tasks are done, report the summary and stop.
If all remaining tasks are blocked, report which are blocked and on what.

### 2. Read context

Read these files (from disk, not memory):
1. The task file printed by `make next-task`
2. The parent PRD referenced in the task's `## Parent PRD` section

Treat the task file and parent PRD as sufficient context for ADR rationale. If the PRD contains ready `Architecture Decision Notes`, do not ask the developer to restate or justify that rationale by default; task execution should focus on implementation research, tests, and verification.

Escalate to the developer only when fresh implementation research reveals a material issue:
- contradiction with current code or schema
- missing approval required by repo rules
- broad rewrite outside the planned slice
- persisted-data or public-contract change not covered by the PRD
- risky behavior or compatibility drift
- materially incomplete rationale needed to implement safely

### 3. Present the task

Before starting work, print:
- Task ID and title
- Number of acceptance criteria
- Blocked-by status (should be clear)
- One-line summary of what will change

### 4. Branch and set status to In Progress

`git switch main && git pull && git switch -c task/TASK-XXX-<slug>`. Then:

Edit the task file's `## Status` section:
```markdown
- [ ] Todo
- [x] In Progress
- [ ] Done
```

### 5. Execute with /python-design-patterns + /tdd

Follow the full task execution protocol (`.agents/docs/task-execution-protocol.md`).

Both skills are **mandatory** for production-code tasks:

1. **`/python-design-patterns` first** — sketch the module shape (deep modules, I/O vs logic split, composition vs inheritance) before writing any test.
2. **`/tdd` second** — red-green-refactor, one acceptance criterion at a time. Never batch tests.

Skipping `/tdd` or batching tests is the #1 recurring gotcha (`.agents/gotchas.md`). Skipping `/python-design-patterns` produces shallow modules and tangled I/O.

Docs/config-only tasks: skip both, apply changes directly.

### 6. Close the task

After all acceptance criteria pass and checks are green:

1. Mark status as Done in the task file
2. Check off all completed acceptance criteria
3. Confirm the error-handling pass and README pass (`.agents/docs/task-execution-protocol.md` § 5): every new failure path tested and handled; progress and design notes updated in `docs/development-history.md` and `docs/design-notes.md`.
4. Run the green gate: `make check && make test`, then `make docker-test`. Both must pass — no "pre-existing failure" exceptions. If the task touched an external-service adapter and credentials are available, also run `make test-integration`.
5. **Run the verification layers** the change touched (unit, runtime, storage, external boundary — playbook: `.agents/docs/task-verification-playbook.md`). Write the `Verified:` block into the commit body, with a labelled reason for every skipped layer. Only then commit.
6. Create one atomic commit referencing the task ID; the `Verified:` block from step 4 goes in the commit body.
   Then push the task branch (`task/TASK-XXX-<slug>`, created from an up-to-date `main` before work starts), open a PR to `main` with the `Verified:` block, and merge it once the gate is green locally and in Docker (`.agents/docs/task-execution-protocol.md` § 9).
7. Run `make next-task` to show what's next

## Rules

- **ONE task per invocation.** Never auto-advance to the next task.
- **Fresh context only.** This skill should be run at the start of a new session, not mid-conversation after other work.
- **Read from disk.** Always read the task file — never rely on conversation memory.
- **Stop on red.** If checks or tests fail, fix them before marking Done. Do not skip.
