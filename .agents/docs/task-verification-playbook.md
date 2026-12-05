# Task Verification Playbook

Done means verified, not just "the diff compiles". Before closing a task, verify at **every layer the change touched**, read each result as a developer, and record the evidence in a `Verified:` block in the task-closing commit body.

## The green gate (always)

```bash
make check   # format check + lint + typecheck
make test    # hermetic unit lane
```

Both must pass. A red gate is never "pre-existing" — fix it.

## Verification layers

| Layer | When it applies | How to verify |
|---|---|---|
| **unit** | Always, for production code | The failing-first test now passes; `make test` green. |
| **runtime** | The change affects what a user sees or does through an entry point (CLI, HTTP, UI, audio) | Run the real entry point with Fakes (offline) or real services, drive the scenario the task describes, and read the output. |
| **storage** | The change writes or changes persisted output (files, DB rows, logs others consume) | Inspect what was actually written; validate it against its schema; check the values, not just the presence of keys. |
| **external boundary** | The change touches an adapter for a real external service | `make test-integration` with real credentials, or a manual run against the real service. |
| **other** | Anything the PRD names (latency budget, audio round-trip, a generated artifact) | The concrete check the PRD's Testing Decisions describe. |

Field names in the `Verified:` block adapt to whatever the slice touched — the rule is **name the layer, name the concrete thing you checked, state the observed value**.

## Read the output as a developer

Exit code 0 and schema-valid output are necessary, not sufficient. Ask whether the **values** are right for the scenario the task is about:

- A run that exits cleanly but produced an empty or default value where real data was expected → failed.
- A persisted record whose fields are present but `null`, empty strings, or defaults → failed.
- A run that only "worked" because a fallback path silently replaced the real one → failed (check the logs / flags that say which path ran).
- Non-deterministic output (LLM prose): judge semantic correctness and the structured fields; don't diff exact wording.

If the consumer of this output would behave wrongly, the layer is not verified.

## Completion report — the `Verified:` block

Put it in the task-closing commit body so it survives squash/rebase and is grep-able (`git log --grep="Verified:"`):

```
Verified:
- unit: make test (PASS, 42 passed)
- runtime: <entry point + scenario> → <observed result> (expected <value>)
- storage: <file/table> → <field>=<value> (non-empty, expected <value>)
- external: make test-integration (PASS) | skipped — see below
Skipped: <layer> — <labelled reason>
Conformance: <bounded boy-scout fixes applied / deferrals logged to .agents/refactor-backlog.md>
```

The `Conformance:` line is optional; include it when the conformance pass changed or deferred something.

## Acceptable skip reasons

Any skip not on this list is treated as unverified:

- "no runtime behaviour changed" — internal refactor, rename, test-only change.
- "no persisted output touched".
- "no external-service adapter touched".
- "pure-refactor task — no runtime layer applies".
- "docs/config-only task".
- "credentials unavailable for <service> — integration lane skipped; Fake-backed runtime check done instead" — only after confirming the keys are genuinely absent, and say so in the PR.

## What NOT to do

- Don't declare done on a code diff alone.
- Don't verify with a different code path than the one users hit (e.g. calling an internal function when the task is about the CLI).
- Don't paste long raw output into the commit — summarize the observed values.
- Don't commit generated runtime output or secrets as "evidence".
