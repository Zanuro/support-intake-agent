---
name: local-claude-review
description: Run the Claude PR-review prompt as a local-only preflight against the current branch diff. Use when the user asks to run the Claude prompt locally, check what Claude would find, avoid future Claude PR comments, or validate PR review findings without posting GitHub comments, committing, or pushing.
---

# Local Claude Review

## Safety Contract

This skill is review-only.

- Do not run `gh pr comment`, `gh pr review`, or any command that posts to GitHub.
- Do not stage, commit, amend, rebase, merge, or push.
- Do not edit files while using this skill unless the user separately asks to fix findings.
- Do not create PR comments or inline code comments.
- Report findings only in the chat.

Allowed read-only commands include `git fetch`, `git status`, `git diff`, `git log`, `rg`, `sed`, `nl`, and test commands when needed to confirm a suspected issue. If the user explicitly says not to fetch, skip `git fetch`.

## Diff Setup

**Default: review everything a reviewer would see if the branch were pushed right now — committed PR commits AND any uncommitted local changes.** The skill exists to catch issues before remote review (a human, or the GitHub `@claude` action if installed), so any local work-in-progress that has not been pushed yet is in scope by default.

### PR mode (user names "the PR", "this PR", a specific PR number, or asks to compare against GitHub review comments)

Fetch the PR head, then run the review against the **union** of (PR-head diff) + (any uncommitted local changes on top of HEAD). Even if HEAD does not match the PR head SHA, surface that gap explicitly and review both.

```bash
gh pr view <PR_NUMBER> --json number,url,baseRefName,headRefName,headRefOid
git fetch origin main
git fetch origin pull/<PR_NUMBER>/head:refs/remotes/origin/pr/<PR_NUMBER>
PR_HEAD=refs/remotes/origin/pr/<PR_NUMBER>
BASE=$(git merge-base origin/main "$PR_HEAD")
git diff --name-only "$BASE" "$PR_HEAD"   # committed PR diff
git diff --name-only HEAD                  # any uncommitted local changes
git status --short                         # untracked files too
```

When reading PR files, use the fetched PR ref for committed lines and the working tree for uncommitted lines:

```bash
git diff --unified=40 "$BASE" "$PR_HEAD" -- path/to/file
git show "$PR_HEAD:path/to/file" | nl -ba | sed -n 'START,ENDp'
git diff --unified=40 HEAD -- path/to/file   # uncommitted modifications
```

If the user **explicitly** says "only the PR commits" or "ignore local changes", drop the uncommitted half. Default is to include it.

### Local-branch mode (user asks to review the local branch, the local working tree, or just "review")

Same defaults — committed-branch diff plus uncommitted working tree:

```bash
git fetch origin main
BASE=$(git merge-base origin/main HEAD)
git diff --name-only "$BASE"          # committed branch diff (includes any unpushed commits)
git diff --name-only HEAD              # uncommitted modifications
git status --short                     # untracked files
```

Do not use `git diff origin/main` as the primary review surface after `origin/main` has advanced; that can include unrelated reverse diffs from already-merged PRs. Use the merge-base diff unless the user asks for a different base.

### State to surface up front

In both modes, before writing findings, state which SHAs / files / uncommitted lines are being reviewed so the user can spot a mismatch (PR head ≠ HEAD, uncommitted file the user thought was clean, untracked file they forgot to add). For PR mode, name the PR head SHA explicitly so it is clear whether the review matches GitHub or unpushed local work.

## Calibration

Remote review may run the same rubric with deeper passes. Local reviews tend to miss real concerns by erring on "fewer findings" — calibrate **toward** flagging every concrete issue tied to a changed line. False positives are cheap (the user reads one line); silent misses are expensive (they ship).

The bar is **"can I name the specific failure mode, the file:line, and the fix?"** If yes, flag it. Do not collapse multiple distinct issues into one bullet — split them.

### Review the diff *in context*, not in isolation

"In the diff" is necessary, not sufficient. Remote review catches findings whose root cause lives in an unchanged function — its `file:line` is unchanged, but the PR's changes elsewhere make the existing bug load-bearing. If the local pass restricts itself to changed lines, it will keep missing these.

Three patterns that demand a context-aware sweep — see **Workflow** step 4:

1. **Spec ↔ code drift.** A spec doc / README / docstring / banner comment that the diff edits (or that I write/update in the same PR) describes behavior X. The function implementing X may not be in the diff. Re-read the function and verify it actually does X. Example: a PR rewrites a spec saying "inputs are normalized to lowercase"; the normalizer never lowercases; a diff-only pass approves it.
2. **Header-comment ↔ implementation drift.** A function whose docstring or banner comment claims behavior X — verify the function actually does X, even if the comment and the function are both unchanged in the diff, as long as the diff touches the surrounding file.
3. **Sibling symmetry.** When a diff edits one of two parallel implementations (`Adapter` ↔ `FakeAdapter`, text entry point ↔ voice entry point, any "X" ↔ "X-for-Y" pair), the right comparison is one sibling against the other — not each against `origin/main`. Missing normalization on one side, missing test on one side, missing security check on one side: all caught by a symmetry pass, all missed by a diff-only pass.

The right test is **"does this PR's reviewer reasonably expect this to be correct?"** — not "is this in the diff?"

## Review Lens — concrete patterns to look for

Walk each category against the actual diff lines. For each pattern, ask "does the diff introduce this?" — if yes, add a finding even if it feels minor.

### Rubric first

Read `.agents/docs/review.md` (what blocks vs. what doesn't, always-check list, banned patterns) and apply it. The patterns below are the concrete things to hunt for in a Python codebase.

### Bugs / correctness

- Mutable default arguments (`def f(x: list[str] = [])`), shared mutable class attributes.
- `datetime.now()` / `uuid4()` / `random` called repeatedly where one captured value was intended; naive vs aware datetimes mixed.
- Off-by-one / boundary errors in validators (inclusive vs exclusive ranges, empty string vs `None`).
- Pydantic models that silently coerce bad input (`str` → `int`, extra fields ignored) where strict validation was intended.
- State machines / multi-step flows: a path that never terminates, can't recover from an invalid step, or skips a required step.
- Exceptions caught too broadly (`except Exception:`) so real bugs become "normal" fallbacks.
- Async: un-awaited coroutines, tasks created and never awaited/cancelled, shared state mutated across concurrent tasks without care.

### Security

- Secrets committed, logged, printed, or included in error messages / stored output.
- PII written to logs or persisted beyond what the feature needs.
- `subprocess` with `shell=True` on interpolated input; `eval`/`exec`/`pickle` on untrusted data.
- Path traversal: user-controlled values used to build filesystem paths.
- Prompt injection: untrusted text placed where it can override system instructions or trigger tools without validation of the resulting action.
- Vendor error payloads forwarded verbatim to the user.

### Resource leaks

- Files, sockets, HTTP clients, audio streams opened without a context manager / `close()`.
- SDK/HTTP clients constructed per call instead of reused.
- Background tasks or threads without shutdown handling.
- Unbounded in-memory growth (history, caches) without a cap.

### Performance

- Independent awaits run sequentially when `asyncio.gather` would do.
- N+1 external calls (one vendor call per item in a loop) where a batch exists.
- Blocking work on a hot path (per turn / per request).
- Re-loading or re-indexing static data on every call.

### Error handling

- `except: pass` / swallowed errors users or operators would want to know about.
- External calls with no timeout, no retry policy, or no fallback when the PRD requires graceful degradation.
- Fallback branches that hide a failure instead of surfacing it.

### Project conventions

Before flagging absence, **check the convention actually exists** in `AGENTS.md`, the PRD's ready Architecture Decision Notes, and `docs/adr/`. Typical cross-checks: TDD, async discipline, no runtime module mutation, typed boundaries, settings-only env reads, Fakes injected by constructor.

### Testing

- New behaviour with no failing-first test → flag.
- Tests that re-declare a helper inline and test the copy instead of importing the source → vacuous.
- Tests that mock your own modules instead of injecting a Fake at the boundary.
- Tests asserting exact non-deterministic text (LLM prose) instead of structure/decisions.
- Hermetic tests that secretly need network or keys; integration tests missing the `integration` marker.

### Type safety

- `Any`, untyped `dict` returns, `# type: ignore` without a reason.
- `cast(...)` hiding a real type mismatch.

### Contracts

- Public contract changes (CLI flags, persisted data format, config/env names) without a PRD decision, migration note, or README update — flag.

## Workflow

1. Confirm working tree status and compute the merge base. In PR mode, fetch the PR head ref. **In both modes, include uncommitted local changes by default** — the review surface is the union of (committed branch / PR diff) and (working-tree diff). State the SHAs and uncommitted-file list up front before writing findings.
2. List changed files (committed + uncommitted + untracked). Prioritize: secrets/config → entry points → state machines / flow control → external-service adapters → data writes / persisted formats → tests → docs.
3. For each file, read the diff with `--unified=12` (or `--unified=40` for dense logic). Walk each changed hunk against the **Review Lens** patterns above. Confirm each suspected issue with a `nl -ba <file> | sed -n 'L,Lp'` read or a targeted `grep` so the file:line in the finding is exact.
4. **Spec-and-symmetry sweep** (mandatory — review the diff *in context*, not in isolation):
   - **Spec ↔ code drift.** For every spec / README / docstring / banner comment touched by the diff (or rewritten in this PR), list the behaviors it claims and grep the code for the implementation of each claim. Open the implementing function and verify it matches, even if the function is unchanged in the diff. A spec that says "inputs are trimmed and lowercased" demands a normalizer that does both; if it doesn't, flag.
   - **Sibling symmetry.** If the diff edits one half of a known pair (`Adapter` ↔ `FakeAdapter`, two entry points over the same use case, a test file for a renamed module), `diff -u` the two siblings (or read them side-by-side) and flag any asymmetry — missing normalization, missing test, missing security check, missing cleanup — unless the asymmetry is explicitly justified.
   - **Caller assumptions.** If the diff changes a function's signature, default, or behavior, grep callers (`rg <name>\\(`) and verify each call site still satisfies the new contract.
5. Run the project-conventions cross-check (`AGENTS.md`, PRD decision notes, `docs/adr/`) for the surfaces the diff touches.
6. Split distinct concerns into separate findings. Do not bundle.
7. If a finding feels borderline, include it as **non-blocking** with the precise failure mode named. Borderline ≠ omit.
8. **Self-check before reporting.** Re-read the Review Lens once and ask: did the diff introduce any secret in logs or output? Any unvalidated external input? Any blocking call in `async def`? Any swallowed exception? Any un-closed resource? Any `Any`? **Did any spec/docstring touched by the diff describe behavior I never verified in the implementing function?** **Did I diff sibling implementations against each other?** If yes and not yet listed, add it.

## Local Output Format

Use this Markdown shape in chat:

```markdown
## Review

**Verdict:** `approve` | `request-changes` | `comment`

### Blocking
- `path/to/file.ext:LINE` — <one-line problem>. Fix: <one-line fix>.

### Non-blocking
- `path/to/file.ext:LINE` — <one-line nit>. Fix: <one-line fix>.
```

Verdict rules:
- **`request-changes`** if any blocking finding.
- **`comment`** if no blocking but ≥ 1 non-blocking.
- **`approve`** only when both sections are empty after the self-check.

Omit empty sections. If both sections are empty, use:

```markdown
## Review

**Verdict:** `approve`

No findings from the local review.
```

Keep the response finding-focused:

- No PR summary.
- No praise.
- No filler.
- Mention that no GitHub comment, commit, or push was made only if it helps reassure the user.
