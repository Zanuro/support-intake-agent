#!/usr/bin/env bash
set -euo pipefail

############################################
# run-tasks.sh — Execute all pending tasks, each in a fresh CLI context.
# Provider-agnostic: supports claude and codex.
#
# Usage:
#   ./.agents/scripts/run-tasks.sh [max_iterations]
#   CLI=codex ./.agents/scripts/run-tasks.sh
#   CLI=claude ./.agents/scripts/run-tasks.sh 5
############################################

############################################
# 1. CLI selection (interactive if not set)
############################################
if [[ -z "${CLI:-}" ]]; then
  echo "Select CLI provider:"
  echo "  1) claude (default)"
  echo "  2) codex"
  printf "Choice [1]: "
  read -r choice
  case "${choice:-1}" in
    1|claude)   CLI="claude" ;;
    2|codex)    CLI="codex" ;;
    *)          CLI="claude" ;;
  esac
else
  CLI="$CLI"
fi

# Live progress for claude: `-p` with the default text format buffers
# everything until the session ends, so the terminal shows nothing while the
# agent works. stream-json + a jq formatter gives per-event progress lines.
# Falls back to the buffered mode when jq is unavailable.
CLAUDE_STREAM=0
if [[ "$CLI" == "claude" ]] && command -v jq &>/dev/null; then
  CLAUDE_STREAM=1
fi

build_command() {
  local prompt="$1"
  case "$CLI" in
    claude)
      if [[ "$CLAUDE_STREAM" == 1 ]]; then
        echo "claude --dangerously-skip-permissions -p --verbose --output-format stream-json"
      else
        echo "claude --dangerously-skip-permissions -p"
      fi
      ;;
    codex)
      echo "codex --full-auto -q"
      ;;
    *)
      echo >&2 "Unknown CLI: $CLI. Supported: claude, codex"
      exit 1
      ;;
  esac
}

# Render claude stream-json events as readable progress lines: assistant text
# verbatim, tool calls as "⏺ <ToolName>". Non-JSON lines (stderr noise) pass
# through untouched; other event types are dropped.
format_stream() {
  jq -Rr --unbuffered '
    . as $raw
    | (try fromjson catch null) as $e
    | if $e == null then $raw
      elif $e.type == "assistant" then
        ($e.message.content[]?
         | if .type == "text" then .text
           elif .type == "tool_use" then "⏺ " + .name
           else empty
           end)
      else empty
      end'
}

# Identical message at both completion sites — early-exit and in-loop.
print_completion_message() {
  echo ""
  echo "All tasks done. Wrap up with either skill (in either order):"
  echo "  /archive          — Fold shipped PRD knowledge into docs/ and docs/adr/, close out .prds/.tasks"
  echo "  /create-draft-pr  — Open a draft PR for this branch (works pre- or post-archive)"
}

############################################
# Temp-file cleanup (fires on EXIT, success OR failure).
############################################
CURRENT_TMPFILE=""
cleanup() {
  local rc=$?
  if [[ -n "$CURRENT_TMPFILE" ]]; then
    rm -f "$CURRENT_TMPFILE"
  fi
  return $rc
}
trap cleanup EXIT

############################################
# 2. OS detection (Linux sandbox check)
############################################
if [[ "$(uname)" == "Linux" ]]; then
  echo "Linux detected."
  if [[ "$CLI" == "claude" ]] && ! command -v bwrap &> /dev/null; then
    echo "Error: bubblewrap not found (required for claude on Linux)."
    echo "Run: sudo apt install bubblewrap"
    exit 1
  fi
fi

############################################
# 3. Iteration count (default = 10)
############################################
MAX_ITERATIONS=${1:-10}

if ! [[ "$MAX_ITERATIONS" =~ ^[0-9]+$ ]]; then
  echo "Error: Iteration count must be a number."
  exit 1
fi

############################################
# 4. Pre-flight check
############################################
echo "Checking pending tasks..."
PREFLIGHT=$(bash .agents/scripts/next-task.sh 2>/dev/null || true)

if echo "$PREFLIGHT" | grep -q "ALL_DONE=true"; then
  print_completion_message
  exit 0
fi

if echo "$PREFLIGHT" | grep -q "NO_TASKS"; then
  echo "No task files found in .tasks/. Run /prd-to-tasks first."
  exit 1
fi

echo "CLI: $CLI"
echo "Max iterations: $MAX_ITERATIONS"
echo "$PREFLIGHT"
echo ""

############################################
# 5. Build the prompt
############################################
PROMPT='Run `make next-task` to find the next unblocked task.
Read the task file, its parent PRD, and .tasks/progress.txt for prior context.
Follow the execution protocol in .agents/docs/task-execution-protocol.md.
Use the `/tdd` skill for implementation (if the task involves code changes) — red-green-refactor per acceptance criterion.
ONE task only. When checks pass:
1. Mark task Status as "- [x] Done".
2. Update ANY OTHER task files that list this task in "Blocked by" (mark dependency as [x]).
3. Append a summary of work to .tasks/progress.txt.
4. Commit.
If `make next-task` reports ALL_DONE=true, output <promise>COMPLETE</promise>.
Green gate before commit: `make check && make test`. Put the `Verified:` block in the commit body
(see .agents/docs/task-verification-playbook.md).
New skills go in .agents/skills/<name>/ only, then: ln -s ../../.agents/skills/<name> .claude/skills/<name>'

############################################
# 6. Automation loop
############################################
CLI_CMD=$(build_command "$PROMPT")

for ((i=1; i<=MAX_ITERATIONS; i++)); do
  echo ""
  echo "-------------------------------------------"
  echo "Iteration $i of $MAX_ITERATIONS ($CLI)"
  echo "-------------------------------------------"

  TMPFILE=$(mktemp "${TMPDIR:-/tmp}/run-tasks-output.XXXXXX")
  CURRENT_TMPFILE="$TMPFILE"

  echo "Working... (streaming output below)"
  echo "==========================================="

  # Run CLI, stream to terminal AND capture to file. The claude branch
  # captures raw stream-json in $TMPFILE (promise/empty checks still work on
  # it) while the terminal gets formatted progress lines.
  if [[ "$CLAUDE_STREAM" == 1 ]]; then
    $CLI_CMD "$PROMPT" 2>&1 | tee "$TMPFILE" | format_stream
    exit_code=${PIPESTATUS[0]}
  else
    $CLI_CMD "$PROMPT" 2>&1 | tee "$TMPFILE"
    exit_code=${PIPESTATUS[0]}
  fi

  echo "==========================================="
  echo "Iteration $i finished."

  result=$(cat "$TMPFILE")

  ############################################
  # 7. Hard failure detection
  ############################################
  if [[ $exit_code -ne 0 ]]; then
    echo "Error: $CLI exited with code $exit_code"
    rm -f "$TMPFILE"
    exit $exit_code
  fi

  if [[ -z "${result// }" ]]; then
    echo "Warning: $CLI produced no output. Stopping to avoid silent looping."
    rm -f "$TMPFILE"
    exit 1
  fi

  ############################################
  # 8. Completion detection
  ############################################
  if grep -q "<promise>COMPLETE</promise>" <<< "$result"; then
    print_completion_message
    rm -f "$TMPFILE"
    exit 0
  fi

  rm -f "$TMPFILE"
done

############################################
# 9. Loop finished without completion
############################################
echo ""
echo "Reached max iterations ($MAX_ITERATIONS) without completing all tasks."
echo "Run again to continue, or check progress with: make next-task"
exit 0
