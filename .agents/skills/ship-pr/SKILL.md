---
name: ship-pr
description: End-to-end ship loop for the current branch. Creates (or reuses) a PR, runs the local Claude review, fixes findings, re-reviews until verdict is `approve`, then pushes the final fix commit and hands the PR to remote review (an `@claude` comment if the repo has the Claude GitHub action, otherwise marking it ready for review). Use when the user says "ship the PR", "create a PR and get it approved", "run local review and @claude when done", "/ship-pr", or anything that means "take this branch all the way to ready-for-review".
---

# Ship PR

## Safety Contract

This skill **does** write to the repo (commits, pushes, opens a PR, posts the remote-review trigger) — but only at the steps documented below. Each writing step happens AFTER the user-visible verdict that authorises it.

- **Never** trigger remote review (the `@claude` comment or `gh pr ready`) until the local review verdict is `approve`.
- **Never** force-push, amend a published commit, or push to `main`.
- **Never** skip pre-commit / pre-push hooks (`--no-verify`).
- **Never** commit secrets / `.env*` files / large binaries (`*.png` screenshots at repo root, `.DS_Store`, etc.) — explicitly add only the files the local review covered.
- If the loop runs more than 5 iterations without converging on `approve`, stop and surface why — do not keep editing blindly.

## When to use

Trigger this skill when the user wants the full ship flow: PR + local review + iterate + GitHub-bot review. Examples:

- "ship this branch"
- "create the PR and get @claude to review"
- "/ship-pr"
- "run the review-fix loop and push @claude when approved"
- "open a PR and don't ping @claude until local review is clean"

Single-step intents have their own skills — prefer those:

- Just open the PR → [`/create-draft-pr`](../create-draft-pr/SKILL.md).
- Just run the local review (no edits, no push) → [`/local-claude-review`](../local-claude-review/SKILL.md).

`ship-pr` orchestrates both plus the iterate-until-approved loop.

## Inputs

- **Branch.** Reads the current branch via `git rev-parse --abbrev-ref HEAD`. Refuses to run on `main` / `master`.
- **PR.** If `gh pr view` resolves a PR for the current branch, reuses it; otherwise opens a new one (filling the title + body from the staged work — see [Creating the PR](#creating-the-pr)).
- **Argument (optional).** Free-text the user passes in is forwarded into the PR body as the high-level intent. If empty, derive from the latest commit subject.

## Workflow

### 1. Pre-flight

Run in parallel:

- `git status --short` — confirm working tree (any uncommitted hunks are in scope; user must decide whether to include them).
- `git rev-parse --abbrev-ref HEAD` — verify not `main`/`master`.
- `git log --oneline origin/main..HEAD` (or merge-base) — confirm the branch actually carries commits.
- `gh pr view --json number,url,headRefOid` — does a PR already exist?

If the branch has uncommitted edits the user has not staged, **ask once** whether to include them. Default to no.

### 2. Create (or reuse) the PR

If `gh pr view` errored (no PR yet):

1. Read `.github/PULL_REQUEST_TEMPLATE.md` if present.
2. Prefer delegating PR creation to `/create-draft-pr` (it resolves the PRD and fills the template). If doing it inline, read the matching PRD — its `## Problem Statement`, `## Solution` and `## Testing Decisions` feed the PR body.
3. If no PRD, summarise the diff yourself: list each user-facing change in 1-2 bullets, and write a Test plan checklist from the touched surfaces.
4. Open the PR via `gh pr create --title "<title>" --body "$(cat <<'EOF' … EOF)"` — title kept under 70 chars. Use conventional-commit style (`feat: …`, `fix: …`).
5. Capture the PR number / URL — every subsequent step references it.

If a PR already exists: capture its number, skip creation, surface the URL.

### 3. Local review loop (max 5 passes)

Invoke `/local-claude-review` against `PR #<num>` and parse the verdict:

- **`approve`** → break, go to [Step 4](#4-push-and-ping-claude).
- **`comment`** (non-blocking only) → ask the user once: "Local review returned `comment` with N non-blocking findings. Fix them or move to GitHub review now?" Default to "fix" if they don't answer within reason; honour their explicit "ship as-is" if they choose that.
- **`request-changes`** → enter the fix sub-loop:
  1. For each blocking finding, apply the suggested fix at the exact `file:line` named. Keep fixes minimal — match the surrounding style.
  2. Re-run the green gate: `make check && make test`.
  3. Commit the fix with `fix(...): address local Claude review on PR #<num>` style messages, summarising the addressed findings in the body. Never `--amend` the published commits.
  4. `git push` the new commit.
  5. Loop back to "Invoke `/local-claude-review`".

If the loop hits **5 iterations** without converging, stop and report:

- which findings keep reappearing,
- which are user/spec decisions the skill can't resolve (e.g., product choices, scope cuts),
- a concrete recommendation (revert + redesign / cherry-pick the safe parts / human review).

### 4. Push and hand off to remote review

Only when the most recent local verdict is `approve`:

1. Sanity-check: `git status --short` is clean, `gh pr view --json headRefOid` returns the same SHA as `git rev-parse HEAD`, working tree matches PR head.
2. Run the final gate one more time (`make check && make test`) — local review can miss a typecheck regression introduced in a late fix commit.
3. Trigger remote review:
   - If `.github/workflows/` contains a Claude review action: `gh pr comment <num> --body "@claude please review this PR."`
   - Otherwise: ask the user to confirm, then `gh pr ready <num>`.
4. Report the PR URL (and the comment URL, if any) back to the user.

### 5. Stop. Do not auto-merge.

`ship-pr` ends at "remote review has been triggered". Merging is the user's call. Do not run `gh pr merge`.

## Implementation details

### Idempotency

- Re-running `ship-pr` on an already-pushed, already-pinged PR is a no-op. Skip steps whose preconditions are already satisfied. The skill should still surface the PR URL + last verdict.
- If `@claude` was pinged but the verdict was actually `comment` (not `approve`), the skill should NOT re-ping; instead it should surface a warning to the user. The trigger comment is a one-shot signal.

### Loop budget

- Max **5** local-review iterations. Each iteration counts against the budget regardless of verdict.
- Within a single iteration, fixing N blocking findings is one commit, not N commits — keep history clean.
- If a fix introduces a *new* blocking finding on the next pass that wasn't in the previous report, that's progress; if the *same* finding repeats verbatim, the fix didn't land — diagnose before re-trying.

### Commit hygiene

- Stage explicitly (`git add <paths>` per finding), never `git add -A` from the repo root — otherwise stray screenshots / debug artefacts ride along.
- Add the co-author / attribution trailer your harness specifies on every fix commit.

### Verdict parsing

`/local-claude-review` emits a Markdown block whose first non-header line reads `**Verdict:** \`approve\`|\`request-changes\`|\`comment\``. Match that token; the rest of the block is the per-finding list to act on.

### Where to write the `@claude` ping

Only `gh pr comment <num> --body "@claude please review this PR."`. Plain English, no emojis, no extra context — the bot doesn't read the body for instructions.

## Examples

### A. Happy path

```text
user: ship this branch
assistant: opens PR #500 → /local-claude-review → verdict approve → pushes nothing
           (no edits needed) → posts "@claude please review this PR." → reports PR URL.
```

### B. Two-pass

```text
user: /ship-pr
assistant: reuses PR #492 (already open) → /local-claude-review → verdict
           request-changes (2 blocking) → applies fixes → commits + pushes → 
           /local-claude-review → verdict approve → posts @claude → reports done.
```

### C. Stuck loop

```text
user: ship this branch
assistant: opens PR #501 → 5 review passes → same blocking finding ("persisted format changed
           without a PRD decision") on every pass → stops → reports "human decision needed:
           is this format change approved?" Does NOT ping @claude.
```

## Failure handling

- **`gh pr create` fails** (e.g., no GitHub remote, no auth) → stop, report the error verbatim, do not try fallbacks. The user usually needs to `gh auth login` or set the remote first.
- **Local-review skill errors out** (e.g., `git fetch` fails) → retry once; if it fails again, treat as "cannot determine verdict", do NOT ping `@claude`.
- **Tests fail after a fix commit** → roll back the failing change in the same commit (don't push a red build) and surface the failure to the user.
- **`gh pr comment` fails after approve** → the PR is in a good state, but the bot wasn't pinged. Tell the user to retry the comment manually; don't loop on it.

## Don'ts

- Don't post the `@claude` comment more than once per PR — the bot interprets repeated pings as new review requests.
- Don't push fixes the local review didn't surface. If you spot something during the fix loop that the review missed, file it as a follow-up issue (or add it to the PR body's Test plan); don't slip it into the same commit.
- Don't merge.
- Don't open multiple PRs for the same branch.
- Don't run this skill on `main` / `master`.
