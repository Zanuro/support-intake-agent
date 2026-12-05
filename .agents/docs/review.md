# Code Review Rubric

Applies to any agent or human reviewing a PR in this repo (Claude, Codex, local review via
`/local-claude-review`, the GitHub action if installed). Coverage stays exhaustive; the **verdict**
is what this calibrates.

## What blocks and what doesn't

**Report everything you find, in ONE pass.** Uncertain or minor findings go under Non-blocking —
never dropped. Several shallow rounds cost far more than one thorough review: each round is a full
fix-verify-push-rereview cycle.

**Request changes only when the finding is material.** Both must hold:

1. It falls in a blocking category — incorrect behaviour, security, data loss or corruption, a
   broken public contract (API, CLI, persisted data format), or a violated non-negotiable from
   `AGENTS.md`.
2. You can state a **concrete, realistic scenario** in which it changes an outcome that matters —
   with the inputs or state that trigger it. "A caller could theoretically pass X" is not a
   scenario; "an empty input crashes the CLI instead of re-prompting" is.

If you cannot write down (2), it is Non-blocking.

**Blast radius is part of severity.** For code that cannot affect runtime behaviour — tests,
tooling, docs — block only when the defect would **silently produce a wrong result someone would
act on**, or would let a test pass while the behaviour it names is broken.

**Never soften these**, whatever the blast radius: a credential or secret handled wrongly (committed,
logged, or echoed), a silent data-loss path, or a test that asserts the bug it is supposed to catch.

## Always check

- New behaviour has a test that would have failed without it (TDD — failing test first).
- Hermetic tests in `tests/unit/` (no network, no keys); real-boundary tests in `tests/integration/`
  marked `integration`.
- No blocking calls inside `async def` (`requests`, `time.sleep`, sync file/network I/O).
- No `Any`, no untyped `dict` returns; full type hints; `X | None`, not implicit optional.
- Config through the settings object, not scattered `os.environ` reads.
- No hardcoded API keys or secrets; `.env` never committed.
- Error messages shown to users don't leak internals (stack traces, raw vendor errors, keys).
- Untrusted input (user text, vendor/LLM responses, files) is validated into typed models with a
  defined recovery path.
- The change follows the ready Architecture Decision Notes of its PRD and the ADRs in `docs/adr/`.
- Docs that describe the changed behaviour (README, `docs/`) still match the code.

## Banned patterns (composition over runtime mutation)

- `sys.modules[...] = ...`
- `setattr(<module>, ...)` to swap behaviour
- Module-level `if FLAG: Name = MockName` toggles
- `install_*` patch functions
- `mock.patch` of your own modules where a Fake injected by constructor would do
- Adapter instantiation outside a factory function or tests (when the port/adapter pattern is used)

## Design

The conformance checklist has one home — `.agents/skills/python-design-patterns/SKILL.md`
§ Conformance checklist. Run it against touched files instead of re-deriving the rules. Do not
demand a port/adapter layout the PRD did not choose; do flag business logic leaking into edges,
adapters, or factories.

## Architectural rules

- Code a reviewer can understand in 30 seconds — simple over clever.
- Small vertical slices, not sweeping refactors.
- No speculative abstractions — build for today.

## Skip

- `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.venv/`, `dist/`, `build/`
- Generated lockfiles unless dependency review is the point
- `.agents/skills/langgraph-*` (vendored upstream skills)
