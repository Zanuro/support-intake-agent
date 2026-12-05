#!/usr/bin/env bash
# next-task.sh — Find the next unblocked Todo task in .tasks/
# Provider-agnostic: works with any AI coding CLI (Claude Code, Codex, opencode, etc.)
# Compatible with bash 3.x (macOS default) and bash 4+.
#
# Exit codes:
#   0 — found a task to execute
#   1 — all tasks are done (or no tasks exist)
#   2 — remaining tasks are all blocked

set -euo pipefail

TASKS_DIR=".tasks"

if [[ ! -d "$TASKS_DIR" ]]; then
  echo "NO_TASKS_DIR=true"
  echo "MESSAGE=No .tasks/ directory found. Run /prd-to-tasks or create task files first."
  exit 1
fi

# Collect task files sorted by name (numeric ID order)
task_files=""
task_count=0
for f in "$TASKS_DIR"/TASK-*.md; do
  [[ -f "$f" ]] || continue
  task_files="$task_files $f"
  task_count=$((task_count + 1))
done

if [[ $task_count -eq 0 ]]; then
  echo "NO_TASKS=true"
  echo "MESSAGE=No task files found in .tasks/. Run /prd-to-tasks first."
  exit 1
fi

# Parse status from a task file: returns "Done", "In Progress", or "Todo"
get_status() {
  local file="$1"
  if grep -q '\- \[x\] Done' "$file" 2>/dev/null; then
    echo "Done"
  elif grep -q '\- \[x\] In Progress' "$file" 2>/dev/null; then
    echo "In Progress"
  else
    echo "Todo"
  fi
}

# Parse blocked-by task IDs from a task file
get_blocked_by() {
  local file="$1"
  local in_blocked=false

  while IFS= read -r line; do
    if [[ "$line" == "## Blocked by" ]]; then
      in_blocked=true
      continue
    fi
    if [[ "$in_blocked" == true ]]; then
      # Stop at next section header
      if [[ "$line" == "## "* ]]; then
        break
      fi
      # Extract TASK-XXX references (print each on its own line)
      if echo "$line" | grep -oE 'TASK-[0-9]+' 2>/dev/null; then
        :
      fi
    fi
  done < "$file"
}

# Check if a task ID (e.g. TASK-006) is done
is_task_done() {
  local task_id="$1"
  local f base
  for f in $task_files; do
    base="$(basename "$f")"
    if [[ "$base" == "${task_id}-"* ]]; then
      [[ "$(get_status "$f")" == "Done" ]]
      return
    fi
  done
  return 1
}

# Count acceptance criteria (checked + unchecked, only in ## Acceptance criteria section)
count_criteria() {
  local file="$1"
  local in_section=false
  local count=0
  while IFS= read -r line; do
    if [[ "$line" == "## Acceptance criteria" ]]; then
      in_section=true
      continue
    fi
    if [[ "$in_section" == true ]]; then
      if [[ "$line" == "## "* ]]; then
        break
      fi
      if [[ "$line" == "- ["* ]]; then
        count=$((count + 1))
      fi
    fi
  done < "$file"
  echo "$count"
}

# Get task title (first H1)
get_title() {
  local file="$1"
  grep '^# ' "$file" | head -1 | sed 's/^# //'
}

# Get parent PRD path
get_parent_prd() {
  local file="$1"
  local in_prd=false
  while IFS= read -r line; do
    if [[ "$line" == "## Parent PRD" ]]; then
      in_prd=true
      continue
    fi
    if [[ "$in_prd" == true ]]; then
      if [[ -n "$line" && "$line" != "## "* ]]; then
        echo "$line"
        return
      fi
      if [[ "$line" == "## "* ]]; then
        break
      fi
    fi
  done < "$file"
}

# Tally
done_count=0
in_progress_count=0

for f in $task_files; do
  status="$(get_status "$f")"
  if [[ "$status" == "Done" ]]; then
    done_count=$((done_count + 1))
  elif [[ "$status" == "In Progress" ]]; then
    in_progress_count=$((in_progress_count + 1))
  fi
done

# Find next executable task
blocked_count=0
for f in $task_files; do
  status="$(get_status "$f")"

  # Skip done and in-progress
  [[ "$status" != "Todo" ]] && continue

  # Check blockers
  blockers="$(get_blocked_by "$f")"
  all_clear=true

  if [[ -n "$blockers" ]]; then
    while IFS= read -r blocker; do
      [[ -z "$blocker" ]] && continue
      if ! is_task_done "$blocker"; then
        all_clear=false
        blocked_count=$((blocked_count + 1))
        break
      fi
    done <<< "$blockers"
  fi

  [[ "$all_clear" != true ]] && continue

  # Found the next task
  title="$(get_title "$f")"
  criteria="$(count_criteria "$f")"
  parent_prd="$(get_parent_prd "$f")"

  echo "TASK_FILE=$f"
  echo "TASK_TITLE=$title"
  echo "TASK_STATUS=Todo"
  echo "PARENT_PRD=${parent_prd:-none}"
  echo "ACCEPTANCE_CRITERIA=$criteria"
  echo "DONE=$done_count/$task_count"
  echo "IN_PROGRESS=$in_progress_count"
  echo "REMAINING=$((task_count - done_count - in_progress_count))"
  exit 0
done

# No unblocked Todo found
if [[ $done_count -eq $task_count ]]; then
  echo "ALL_DONE=true"
  echo "DONE=$done_count/$task_count"
  echo "MESSAGE=All $task_count tasks are complete. Run /archive when ready."
  exit 1
else
  echo "ALL_BLOCKED=true"
  echo "DONE=$done_count/$task_count"
  echo "IN_PROGRESS=$in_progress_count"
  echo "BLOCKED=$blocked_count"
  echo "MESSAGE=No unblocked Todo tasks. $in_progress_count in progress, $blocked_count blocked."
  exit 2
fi
