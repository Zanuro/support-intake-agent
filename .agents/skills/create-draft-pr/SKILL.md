---
name: create-draft-pr
description: Open a DRAFT GitHub PR for the current branch, filling .github/PULL_REQUEST_TEMPLATE.md from the matching PRD in .prds/ (or from the task commit log). Use when the user has finished a task and wants to open (but not publish) a PR — e.g. "open a draft PR", "create the PR", "/create-draft-pr".
---

# Create Draft PR — PRD → `.github/PULL_REQUEST_TEMPLATE.md` → `gh pr create --draft`

Open a **draft** GitHub PR for the current branch, populating the repo PR template from the matching PRD in `.prds/`. The skill stops at draft — marking ready-for-review stays a human step so the user can sanity-check the body and any `<!-- fill in -->` placeholders.

**Pre-condition:** The user has finished committing their work on a feature/fix branch. A matching PRD in `.prds/` is **preferred but optional** — when present, behavior is unchanged; when absent (typical after `/archive` moved it to `.prds/archive/`), the skill enters **git-log mode** and synthesizes the PR `### Description` and `### Tests` from `git log main..HEAD`. The skill prints a one-line mode indicator so the developer knows which source produced the body.

## Process

### 1. Resolve the PRD (or enter git-log mode)

- Current branch: `git rev-parse --abbrev-ref HEAD`. Abort if on `main` or `master`.
- Derive the candidate PRD path by stripping the conventional-commit prefix:
  - `feat/foo-bar` → slug `foo-bar`
  - `fix/foo-bar` → slug `foo-bar`
  - `chore/|refactor/|docs/|test/|perf/` → same stripping rule
  - No prefix → slug `<branch>`
  - Candidates, in order: `.prds/<slug>.md`, `.prds/*-<slug>.md` (numbered PRDs), then the same two under `.prds/archive/`.
- Branch the resolution into one of three cases:
  1. **PRD-for-branch present.** Read it in full. Set mode to `prd`.
  2. **PRD-for-branch absent but `.prds/*.md` has siblings.** Use `AskUserQuestion` to offer a picker. Options: each sibling PRD file, plus a new **"skip — derive from git log"** option. Picking a PRD reads it in full and sets mode to `prd`. Picking "skip" sets mode to `git-log`.
  3. **No active PRD matches and none to pick from.** Proceed PRD-less. Set mode to `git-log`.
- Print the mode indicator on its own line so the developer knows which source feeds the body:
  - mode `prd`: `Using PRD <path> for Description + Tests.`
  - mode `git-log`: `No PRD found — deriving Description + Tests from git log main..HEAD.`

### 2. Pre-flight checks (read-only, in order)

Stop on the first failure with a plain-English explanation — do NOT try to auto-recover.

| Check | Command | If it fails |
|---|---|---|
| Working tree clean | `git status --porcelain` | Tell user to commit or stash, then rerun. Do not commit for them. |
| Remote exists | `gh repo view --json nameWithOwner` | Tell user to set up the `origin` remote. |
| Branch has upstream | `git rev-parse --abbrev-ref --symbolic-full-name @{u}` | Ask user (via `AskUserQuestion`, options "push now" / "cancel") whether to run `git push -u origin <branch>`. This is a shared-state action — require explicit confirmation every time, even under auto mode. Never force-push. |
| No open PR exists | `gh pr list --head <branch> --state open --json number,url,isDraft` | Print the URL and stop. Do not open a second PR. |

### 3. Extract fields from the PRD + commit log

Build the PR body by merging PRD content into `.github/PULL_REQUEST_TEMPLATE.md`. **Read the template at runtime** — do not hard-code it here, so template edits don't require a skill change.

Let `COMMITS` = `git log main..HEAD --format=%s%n%b`.

| Template field | Source | Fallback |
|---|---|---|
| Issue / reference fields | First match of `#\d+`, `TASK-\d+`, or a GitHub issue URL found in the PRD body or `COMMITS` | `<!-- fill in -->` |
| Any other reference field the template has | Fill only from explicit evidence in the PRD or `COMMITS` | `N/A` or `<!-- fill in -->` |
| `### Description` | **mode `prd`:** condensed 2–5 sentences from PRD `## Problem Statement` + `## Solution`. Plain prose, not bullet-dump. Mention the user-visible impact if the PRD's User Stories name one. **mode `git-log`:** condensed 2–5 sentences synthesized from `git log main..HEAD --format=%s%n%b`, grouped by related task commits and leading with the user-visible change. Filter out bookkeeping commits (e.g., `chore: update progress.txt`, `chore: bump version`). Plain prose, not a commit-subject dump. | — (always filled; the source switches by mode) |
| `### Tests` | **mode `prd`:** PRD `## Testing Decisions`, reformatted as a short bulleted list of what was tested and how (unit / integration / runtime / storage). If the branch has a `Verified:` block in its latest commit body (`git log -1 --format=%B`), append it verbatim under a `**Verification layers:**` sub-heading. **mode `git-log`:** every `Verified:` block from `git log main..HEAD --format=%B`, deduplicated and grouped by layer (unit / integration / runtime / storage / etc.). Never fabricate. | `<!-- fill in -->` (mode `git-log` falls back to this when no `Verified:` blocks are present in any task commit) |
| Screenshot / demo sections | Leave the template's HTML comment untouched | — |
| Checklist | Reproduce the template's checklist verbatim, all unchecked | — |

**Do not** summarize User Stories, Implementation Decisions, or Out of Scope into the PR body — they are PRD-internal. Reviewers read the PRD via the repo if they need them.

### 4. Title

Default in this order:
1. The PRD's first `# H1` line if present and concise (< 70 chars).
2. Otherwise: PRD filename, kebab-to-space-cased, prefixed by the branch type when obvious:
   - branch `fix/...` → `fix: <pretty name>`
   - branch `feat/...` → `feat: <pretty name>`
   - else → `<pretty name>`

Keep it under 70 chars. Do not append issue/task numbers; the user can edit the title in the preview.

### 5. Preview and confirm

Write the full title and body to `/tmp/<branch-slug>-pr-body.md`. Print both to the user, verbatim, with a short header:

```
About to open DRAFT PR:
  base: main
  head: <branch>
  title: <title>

---- body ----
<body>
----

Proceed?
```

Ask via `AskUserQuestion` with options: "Open the draft PR", "Edit first", "Cancel". On "Edit first", accept the user's edits (free-text), rewrite the temp file, and re-prompt. On "Cancel", stop and leave the temp file in place so the user can reuse it.

Creating a PR is a shared-state action — **never skip this confirmation**, even under auto mode.

### 6. Create the draft PR

```bash
gh pr create --draft \
  --base main \
  --title "<title>" \
  --body-file /tmp/<branch-slug>-pr-body.md
```

- Never pass `--fill` (it overrides the body).
- Never pass `--reviewer`, `--assignee`, `--label`, or `--milestone` — out of scope.
- Do not retry on failure; surface the `gh` error to the user and stop.

### 7. Report

Echo the returned PR URL. Then print:

```
Draft PR created: <url>

Next:
- Review the body — fill any <!-- fill in --> placeholders.
- When ready, mark it ready for review in GitHub (or `gh pr ready <number>`).
```

List the placeholders that remain (by name: `Issue`, `Tests`, etc.) so the user knows exactly what to finish.

## Halt conditions — summarized

Stop with a clear message, do NOT proceed, when any of the following hold:

- Current branch is `main`/`master`.
- Working tree dirty.
- No remote / no upstream and user declined to push.
- An open PR already exists for the branch.
- User picked "Cancel" in the preview step.
- `gh pr create` returned non-zero.

## Key principles

- **Draft-only.** The skill never marks a PR ready for review. That's a human gate.
- **PRD-optional with git-log fallback.** The matching PRD is preferred but not required. When absent, `### Description` is synthesized from `git log main..HEAD` task commit subjects/bodies and `### Tests` is synthesized from `Verified:` blocks in task commit bodies. The git log + `Verified:` convention (see `.agents/docs/task-verification-playbook.md`) is the contract for this fallback path.
- **One PRD, one PR.** If multiple PRDs apply, ask the user to pick one; don't merge them.
- **Read the template at runtime.** The skill's job is extraction + merging, not templating. Template edits should just work.
- **Confirm shared-state actions.** Push and `gh pr create` always require explicit user approval, even under auto mode.
- **Fill what you know, flag what you don't.** Placeholders (`<!-- fill in -->`) are better than guesses for `Issue`, references, or missing Tests content.
