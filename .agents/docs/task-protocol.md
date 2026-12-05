# Task Protocol

## Scope discipline
Stay within the assigned task. If ambiguous, stop and clarify before writing code.

## Reasoning before code
State: what test, what it verifies, implementation approach. 2-4 sentences max.

## Atomic commits
One commit per completed task. No push unless requested.

## Execution discipline
One task per session. After creating task files, END the planning session.
Execute each task in a FRESH session — run `make next-task` to find it.

Why: context degrades after 2-3 tasks — tool outputs and diffs from completed
tasks dilute attention. Fresh context = full attention on the current task.

See `.agents/docs/task-execution-protocol.md` for the full execution protocol.

## Blocked?
Stop immediately, explain what's blocking, suggest 1-2 options with a recommendation. No TODOs as workarounds.

---

# Plan Mode / PRD

- Extremely concise. Sacrifice grammar for concision.
- **Research first.** Before proposing architecture or implementation, check current library documentation and established patterns relevant to the task. Ground decisions in real documentation, not assumptions.
- Reference sources when a design decision is based on a specific doc or pattern.
- End with an unresolved-questions list, if any.
- Prefer the `write-a-prd` skill.
