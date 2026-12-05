---
name: archive
description: Update docs/architecture.md, docs/specs/, docs/adr/ (and README.md when usage changed) with knowledge from completed PRDs, move their .prds/ and .tasks/ files into archive/ subfolders, and commit. Use after task execution is complete and developer is satisfied with results.
---

# Archive — Doc Maintenance and Cleanup

Update `docs/architecture.md` (the MAP), the relevant spec files in `docs/specs/`, `docs/adr/`, and `README.md` (when setup or usage changed) with knowledge from completed PRDs, then move their working files out of the active set. Archive also creates accepted ADRs from shipped architecture decision notes when completed work proves the decision actually landed.

**Pre-condition:** All task work is already committed. This skill only updates documentation and cleans up. If anything goes wrong, revert the archive commit — no code is at risk.

## Process

### 1. Read the MAP and list spec files

Read `docs/architecture.md` in full. It is the MAP — system overview, module layout, and component catalog. Keep it slim.

Then list `docs/specs/` (create it on first need) to know what spec files exist. Also scan `docs/adr/` if it exists so you know the current ADR numbers and index state. Do NOT read all spec files or ADRs upfront — you will read only the ones relevant to each completed PRD and any ADR index or template files needed by step 3.5.

### 1.5. Classify PRDs (completed vs active vs un-started)

`/archive` MUST archive only PRDs whose work has actually shipped. PRDs without started work, or with work still in progress, are preserved verbatim. This is the safety net that keeps in-flight planning in the active set.

For each file `P` in `.prds/*.md`, classify by inspecting the tasks that reference it as their `## Parent PRD`:

| Tasks referencing `P` | Classification | Action downstream |
|---|---|---|
| ≥ 1 task, **all** marked `- [x] Done` | **COMPLETED** | Archive: doc updates + move `P` and its tasks to `archive/` |
| ≥ 1 task, **any** task not Done | **ACTIVE** | Skip: do not read, do not update docs from it, do not move |
| 0 tasks (none generated yet) | **UN-STARTED** | Skip: do not read, do not update docs from it, do not move |

**How to detect parentage and Done state:**

- Active tasks live at `.tasks/*.md` and contain a `## Parent PRD` heading whose next non-blank line is the relative path to their PRD (e.g., `.prds/003-retry-policy.md`). Match line-anchored exact:

  ```bash
  # Tasks parented to a given PRD path:
  grep -lF "${prd_relpath}" .tasks/*.md 2>/dev/null \
    | xargs -r grep -l "^## Parent PRD$" 2>/dev/null
  ```

  (The double-grep guards against the relative path appearing in some other context inside a task.)

- A task is Done when its `## Status` block contains the literal line `- [x] Done`. Any other state (`- [ ] Done`, missing block, malformed) means **not Done** — defensive default keeps PRDs that are mid-edit.

**Print the classification table up front** so the user sees what archive will touch before any state changes:

```
Classifying PRDs:
  COMPLETED  .prds/<name>.md  (N tasks, all Done) → will archive
  ACTIVE     .prds/<name>.md  (N tasks, K Done)   → will skip
  UN-STARTED .prds/<name>.md  (no tasks yet)      → will skip
```

**Halt condition:** if `COMPLETED` is empty, print the table, print `No completed PRDs to archive — nothing to do.`, and stop. Do not proceed to steps 2–7.

`COMPLETED_PRDS` (the list of PRD paths from the COMPLETED row) is the working set for steps 2, 4, and 5. Active and un-started PRDs are not read and not moved.

### 2. Read completed PRDs

Read every PRD in `COMPLETED_PRDS` (from step 1.5). For each PRD, understand:
- What feature or change was built
- Why it was built (problem statement, motivation)
- What architectural decisions were made
- Which `## Architecture Decision Notes` are ready, request `Archive action: create ADR if shipped`, and have shipped evidence
- What was explicitly out of scope

### 3. Read git history

Run `git log --oneline -30` (or more if needed) to see recent task commits. This shows what actually changed in the codebase — the PRD describes intent, but git shows reality. Cross-reference PRD plans with actual commits to identify:
- What was implemented as planned
- What was deferred or descoped
- Any implementation details not captured in the PRD
- Which architecture decision notes are confirmed by the shipped commits, task acceptance criteria, and affected docs or code

### 3.5. Create accepted ADRs for shipped architecture decision notes

Process ADRs only for `COMPLETED_PRDS`. Active and un-started PRDs are not ADR sources because they do not represent shipped reality.

For each completed PRD:

1. Scan `## Architecture Decision Notes`. If the section is absent, skip ADR creation for that PRD.
2. Consider only notes with `Status: ready` and `Archive action: create ADR if shipped`. Skip notes marked `unresolved`, `no ADR needed`, or `needs human review`.
3. Cross-check each candidate against git history and the parented tasks. Create an ADR only when the decision described by the note actually shipped and the completed tasks or commits provide confirmation evidence.
4. If the note was planned but did not ship, skip ADR creation and record the skip reason in the archive summary or commit body.
5. If implementation materially differs from the note, write the ADR only when the PRD rationale still explains the shipped decision. If the shipped rationale would require human clarification, skip ADR creation, keep current-state docs factual, and record the skip reason. Do not invent rationale during archive.

When at least one accepted ADR will be written, initialize `docs/adr/` if needed:

- `docs/adr/README.md` is the index and maintenance guide.
- `docs/adr/TEMPLATE.md` is the copy source for new records.
- ADR files use four-digit numbers and kebab-case titles, for example `0007-llm-provider-choice.md`.
- Scan existing `docs/adr/[0-9][0-9][0-9][0-9]-*.md` files, choose the next number, and never renumber existing ADRs.

Archive-created ADRs must use `accepted` status because archive only processes completed PRDs. Each record must include:

- source PRD, task file, and commit references
- context
- decision
- alternatives considered
- consequences, including positive and negative tradeoffs
- risks and mitigations
- confirmation evidence proving the decision shipped or remains enforced

Update `docs/adr/README.md` whenever an ADR is added or an ADR status changes. If an existing ADR is deprecated or superseded, update the status in both the ADR file and the index; do not rename or renumber the file.

**Supersede sweep (required whenever step 3.5 writes a new ADR).** ADRs are immutable and are NEVER deleted — the log's value is the decision history, and deletion breaks commit-body and spec references (industry consensus: supersede, don't remove). Growth is managed by status, not pruning:

1. For each new ADR, check whether the shipped decision replaces or partially invalidates any existing ADR. Search the index by topic keywords (the new ADR's slice, module, or subject) rather than reading all records.
2. For each ADR it replaces: flip that ADR's status to `superseded by ADR-NNNN` (or `deprecated` when nothing replaces it, e.g. the feature was removed), add a one-line forward link at the top of the old record, and reference the old ADR from the new one's context section. Partial invalidation gets a scoped note (e.g. "retry policy superseded by ADR-0009; provider choice still stands").
3. Update both index rows.

**Index hygiene.** Keep the README index scannable: `superseded` and `deprecated` rows live in a separate **Historical** section/table below the active index (move the row, never the file). If the Historical section doesn't exist yet, create it the first time a row moves there.

**Consolidation ADR (rare, allowed).** When a sweep reveals a cluster of ≥3 related ADRs that have been piecemeal-invalidated and no single record states the current position, archive may write one consolidation ADR that restates the current decision and supersedes the cluster (each old record gets the status flip + link per the sweep). This is the only sanctioned form of ADR compaction; deleting or merging record files is not.

### 4. Route updates to the correct files

Iterate only over PRDs in `COMPLETED_PRDS` (from step 1.5). Active and un-started PRDs may describe features that have not shipped yet — documenting them now would mis-state the system. Use this routing table to decide which file(s) to update for each completed PRD. If step 3.5 created an ADR, link that ADR from the current-state doc section that now describes the shipped behavior or durable process rule:

| If the PRD changes... | Update this file |
|---|---|
| Module layout, components, data flow, external services | `docs/architecture.md` |
| A public contract (API, CLI, persisted data format, config) | `docs/specs/<topic>.md` (create on first need, one file per topic) |
| Setup steps, commands, env vars, usage | `README.md` |
| A durable process rule for agents | `AGENTS.md` (surgical; only when the PRD explicitly changes a rule) |

A single PRD may touch multiple files. Read only the relevant spec file(s) before updating them.

For each affected file:

1. **Read the file** — understand what it says today
2. **Determine what changed** — based on the PRD and git history
3. **Edit only the affected parts** — add new entries, update descriptions, change status markers
4. **Preserve everything else verbatim** — do not reformat, reword, or reorganize untouched content

**Rules:**
- **Surgical updates only.** Never rewrite a full section when a few lines changed. If you added one endpoint, add one line to the endpoint table — don't regenerate the table.
- **Match the existing style.** If the section uses a table, add a table row. If it uses bullet points, add a bullet. Don't change the formatting convention.
- If step 3.5 created an ADR, add a nearby link from the relevant current-state doc section. Use the ADR link to explain why the documented behavior exists, not as a substitute for documenting what exists now.
- **If a PRD adds a new module or component,** add it to the component catalog in `docs/architecture.md`.
- **Growth monitoring.** If any spec file grows past ~150 lines after your update, flag it in the commit message (e.g., `⚠ docs/specs/storage.md now 165 lines`). Do not auto-split — just flag for human review.
- **Derive the feature name** from the PRD filename or its title. Use this for the commit message in step 6.

### 5. Move completed working files to archive (selective)

`.prds/` and `.tasks/` are committed in this repo, so the planning trail is part of the project history. Move — don't delete — only the PRDs in `COMPLETED_PRDS` and the task files parented to them. Active and un-started PRDs and their tasks stay where they are. `make next-task` only globs top-level `.tasks/TASK-*.md`, so archived tasks drop out of the active set.

For each `prd` in `COMPLETED_PRDS`:

```bash
mkdir -p .prds/archive .tasks/archive
for task in $(grep -lF "$prd" .tasks/*.md 2>/dev/null); do
  # Confirm the path appears under the `## Parent PRD` heading, not by accident
  if awk '/^## Parent PRD$/{flag=1; next} /^## /{flag=0} flag' "$task" \
       | grep -qxF "$prd"; then
    git mv "$task" .tasks/archive/
  fi
done
git mv "$prd" .prds/archive/
```

After the loop, move `.tasks/progress.txt` to `.tasks/archive/progress-<feature-name>.txt` only if no `.tasks/*.md` files remain.

**Never** move or delete `.prds/*.md` / `.tasks/*.md` with a wide glob — classification in step 1.5 is what decides.

### 6. Commit

Create a single commit with the documentation updates and cleanup:

```bash
git add docs/ README.md AGENTS.md .prds/ .tasks/
git commit -m "docs: update specs after <feature-name>"
```

Replace `<feature-name>` with a short name derived from the PRD (e.g., `retry-policy`, `storage-format`). If multiple PRDs were processed, use a comma-separated list or a general term. If any PRDs were preserved by step 1.5 (active or un-started), append a one-line note in the commit body so the survivor list is grep-able later, e.g.:

```
docs: update specs after retry-policy

Kept (active/un-started): 004-voice-channel.md
```

### 7. Print reminder

After committing, look up any PR for the current branch (any state — open, draft, closed, merged):

```bash
PR_URL=$(gh pr list --head "$(git rev-parse --abbrev-ref HEAD)" --state all --json url --jq '.[0].url' 2>/dev/null || true)
```

**If a PR exists** (`PR_URL` is non-empty), print:

```
Archive complete. Review doc changes with `git diff HEAD~1` before pushing.
PR: <url>
```

**If no PR exists** (`PR_URL` is empty), print:

```
Archive complete. Review doc changes with `git diff HEAD~1` before pushing.
No PR found for this branch — run `/create-draft-pr` to open one. The skill works post-archive: Description and Tests are derived from your task commit log.
```

The developer should review the diff to confirm the documentation accurately reflects what was built.

## Key Principles

- **Non-fatal.** Task implementation is already committed. The archive commit only touches docs. Worst case: `git revert HEAD` and update docs manually.
- **Surgical, not generative.** You are updating an existing document, not writing a new one. Read first, understand the structure, then make targeted edits.
- **Reality over intent.** If the PRD planned something but git shows it was not implemented, document what actually exists — not what was planned.
- **ADRs only after ship.** Create accepted ADRs only from completed PRDs, ready architecture decision notes, and git/task evidence that the decision actually shipped. Skip unshipped or unclear rationale instead of inventing history.
- **Selective move.** Only PRDs whose tasks are all `Done` are archived. Active and un-started PRDs stay in the active set. Step 1.5 is the safety net that gates step 5.
- **One commit.** All doc updates and moves go in a single atomic commit.
