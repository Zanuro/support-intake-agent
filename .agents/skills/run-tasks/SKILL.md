---
name: run-tasks
description: Run all pending tasks from .tasks/ sequentially, each in a fresh CLI context. Use when user says "run the tasks", "execute all tasks", "work through the tasks", or wants hands-off task execution.
---

# Run Tasks

Execute all pending tasks from `.tasks/` sequentially. Each task runs in a **fresh CLI session** to prevent context degradation.

## Process

### 1. Check pending tasks

Run `make next-task` to see what's pending. Show the user:
- How many tasks remain
- Which task is next
- Total done vs remaining

### 2. Confirm with user

Before starting, confirm:
- The CLI to use (default: `claude`, also supports `codex`)
- Max iterations (default: 10)

### 3. Execute

Run the automation loop:

```bash
make run-tasks                    # default: claude
CLI=codex make run-tasks          # use codex
MAX_ITERATIONS=5 make run-tasks   # limit iterations
```

This calls `.agents/scripts/run-tasks.sh` which:
1. Finds next unblocked Todo task via `make next-task`
2. Spawns a fresh CLI session with the task
3. The fresh session reads the task file, follows TDD, runs the green gate and the verification layers, writes the `Verified:` block per `.agents/docs/task-verification-playbook.md`, marks Done, commits
4. Loops to the next task
5. Stops when all tasks are Done or max iterations reached

### 4. Report results

After the script finishes, run `make next-task` to report final status.

## Important

- Each task gets a **fresh context** — this is the whole point
- The script handles errors: if a CLI session fails, it stops (no silent failures)
- If not all tasks complete, user can run again to continue
- This skill runs the shell script — it does NOT execute tasks inline in this session
