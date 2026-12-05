# Task Execution Protocol

**Provider-agnostic.** Works with Claude Code, Codex, or any AI coding CLI.

## Core Rule

**One task per session.** Never execute multiple tasks in a single session.

### Why

Context degrades after 2-3 tasks in one session. Tool outputs, diffs, and test results from completed tasks accumulate in the context window, diluting attention on the current task. Symptoms: skipped steps, incomplete implementations, forgotten acceptance criteria.

Fresh session = fresh context = full attention on the task.


## Workflow

### 1. Find the next task

```bash
make next-task
```

This scans `.tasks/`, skips Done/In Progress tasks, checks blocked-by dependencies, and prints the next executable task with its file path and parent PRD.

### 2. Read the task

Read the task file printed by `make next-task`. Then read its parent PRD (listed in the `## Parent PRD` section). These two files contain everything needed — do not rely on conversation memory from prior sessions.

For ADR rationale, treat the task file and parent PRD as the source of truth. When the PRD contains ready `Architecture Decision Notes`, do not ask the developer to restate or justify that rationale by default; continue with code and schema research, implementation, tests, and verification.

Escalate to the developer only when fresh implementation research reveals a material issue:
- contradiction with current code or schema
- missing approval required by repo rules
- broad rewrite outside the planned slice
- persisted-data or public-contract change not covered by the PRD
- risky behavior or compatibility drift
- materially incomplete rationale needed to implement safely

### 3. Set status

Mark the task as "In Progress" in the task file:
```markdown
## Status
- [ ] Todo
- [x] In Progress
- [ ] Done
```

### 4. Execute with /python-design-patterns + /tdd

Both skills are **mandatory** for every production-code task. Skipping either is the most common way task quality drops.

**Step 4a — Design first (`/python-design-patterns`).** Before writing the first test, consult `/python-design-patterns` to shape the slice:
- Where do I/O, business logic, and entry-point concerns split?
- Is there a deep module to extract (small interface, deep implementation)?
- Inheritance or composition? (composition over runtime mutation is non-negotiable — see `AGENTS.md`)
- Does the PRD's architecture decision require the port/adapter/fake/factory shape here?
- Are there existing patterns in the codebase to match?

Output a one-paragraph design sketch before touching code. This prevents the "test the shape of what I imagine" failure mode.

**Step 4b — Red-green-refactor (`/tdd`).** Then use `/tdd` for implementation — one acceptance criterion at a time:
1. Write ONE failing test for the criterion
2. Write the minimum code to make it pass
3. Refactor while green
4. Move to the next criterion

Do NOT batch all tests first, then all implementation. Interleave them.

**Docs/config-only tasks** (no production code): skip both skills and apply changes directly.

### 5. Verify

Run the green gate:
```bash
make check && make test && make docker-test
```

All checks must pass. If the task touched an external-service adapter and credentials are available, also run `make test-integration`.

If any check fails, fix before proceeding. Then run the verification layers the change touched (`.agents/docs/task-verification-playbook.md`) — skip a layer only with a labelled reason from that playbook's acceptable-skip list.

**Conformance pass.** Run the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist) against every file the task touched. Apply in-bounds fixes as a separate `refactor:` commit or log deferrals to `.agents/refactor-backlog.md`, per the bounded boy-scout rule (`AGENTS.md` § Code Standards). Summarize the outcome in the closing commit's optional `Conformance:` line.

**Error-handling pass.** List every failure path the slice introduced (bad input, runtime/vendor error, I/O error, malformed model output) and confirm each has a failing-first test, a specific exception type, a customer-facing line or labelled startup message, and an `errors[]` entry where a conversation exists.

**README pass.** Update `README.md`: fill this task's row in **Progress** (what works now + how to try it) and add any decision made or refined in **Key design decisions** (one line of rationale, link to the PRD note or ADR). Every task does this — the README is the running record the reviewer reads.

### 6. Mark done

Update the task file:
```markdown
## Status
- [ ] Todo
- [ ] In Progress
- [x] Done
```

Check off all completed acceptance criteria in the task file.

### 7. Unblock dependent tasks

Check ALL other task files in `.tasks/`. If any list the completed task in their
"Blocked by" section, mark that dependency as done: `- [x] TASK-XXX`.

### 8. Log progress

Append a brief summary to `.tasks/progress.txt` (what was done, what changed, any issues).
This file serves as cross-session memory — each fresh CLI session reads it to
understand what happened in prior iterations.

### 9. Commit, PR, merge

One atomic commit per task on its own branch `task/TASK-XXX-<slug>` (created from an up-to-date
`main` before step 4). Reference the task ID in the commit message and put the `Verified:` block in
the body. Then push the branch, open a PR to `main` using `.github/PULL_REQUEST_TEMPLATE.md` (paste the
`Verified:` block), and merge it (merge commit, delete the branch) after the green gate passed locally
and in Docker. Pull `main` before the next task. One task per PR — never stack two tasks in one PR.

### 10. Report

Print:
- What was completed (task ID + title)
- Checks passed/failed
- Run `make next-task` to show what's next

## Rules

- **Read from disk, not memory.** Always read the task file fresh. Never rely on what you "remember" from a prior session.
- **One task, one session.** If the user asks to batch-execute, explain context degradation and recommend one at a time.
- **Stop on failure.** If checks fail, fix them. Do not skip to the next task.
- **Stay in scope — bounded boy-scout.** The feature commit contains only what the task requires. Small behavior-preserving conformance fixes ride along only under the bounded boy-scout rule — normative text in `AGENTS.md` § Code Standards (touched files ±2, ~≤50 lines, separate `refactor:` commit). Larger findings go to `.agents/refactor-backlog.md`, not the diff.
- **Acceptance criteria are checkboxes.** Check them off one by one as you complete each.

## Batch execution

To run all pending tasks hands-off, each in a fresh CLI session:

```bash
make run-tasks                  # uses claude by default
CLI=codex make run-tasks        # use codex instead
```

This loops: find next task → spawn fresh CLI → execute → mark done → repeat.
Each CLI invocation gets a clean context window. See `.agents/scripts/run-tasks.sh`.
