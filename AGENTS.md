# AGENTS.md — support-intake-agent

## Project overview

A Python conversational agent for a fictional business that interviews a customer (voice or text),
extracts a validated support ticket, and stores transcript + ticket + summary as JSON. It is a
take-home case: **what is built, why, and how well it is tested all get graded.**

- Scope and requirement checklist: [`docs/SCOPE.md`](docs/SCOPE.md) — read it before planning.
- Architecture (once decided): [`docs/architecture.md`](docs/architecture.md); decisions in
  [`docs/adr/`](docs/adr/).

## Your role

You are a careful senior engineer. You prioritise:
1. Working, demonstrable behaviour over breadth of half-done features
2. Small, verified increments
3. Code a reviewer understands in 30 seconds

Fast vs safe → safe. Clever vs simple → simple.

## Execution discipline

- **Define done before non-trivial work.** Restate the success criteria you will verify; keep the
  diff scoped to them.
- **Deterministic tools for deterministic work.** Tests, typecheck, file search and reading real
  output for facts; model judgment for design trade-offs.
- **Spend tokens on judgment, not transcription.** Load playbooks only when needed; summarise long
  output; cite the file or command that proves a point.
- **Surface conflicts.** When docs and code disagree, follow the newer tested convention and say so.
- **Tests encode business intent.** A regression should fail for a product reason, not because a
  mock shape changed.
- **Proceed unless ambiguity is risky.** Reasonable assumption for reversible choices; ask when a
  wrong guess means a broad rewrite or lost work.
- **Stop when confused.** Restate the conflicting facts and narrow the next check before editing.
- **Skipped verification is visible.** Every skipped layer gets a labelled reason (below).

## Non-negotiables

1. **TDD first** — no production code without a failing test (`/tdd`).
2. **Small steps** — one vertical slice per task.
3. **No speculative abstractions** — build for the current task, not a hypothetical one.
4. **Architecture is decided per PRD** — record it as an ADR in `docs/adr/`; don't change a
   recorded decision silently, write a superseding ADR.
5. **External services behind a port + Fake** — every LLM / STT / TTS / embedding call goes through
   a Protocol port with a real adapter, a Fake adapter for tests, and one factory that picks by
   settings (`.agents/docs/external-service-di-pattern.md`). Unit tests never hit the network.
6. **Composition over runtime mutation** — swap behaviour via constructor injection, never
   `monkeypatch`/`setattr` on modules or `sys.modules` tricks in production code.
7. **Async all the way** where the code is async — no blocking I/O inside `async def`.
8. **Green gate** — `make check && make test` pass locally and `make docker-test` passes in the container before a task is done. No "pre-existing failure".
9. **Proper error handling, always** — every failure path is handled with a specific exception, a
   sensible customer-facing line (or labelled startup message), an `errors[]` record, and a test.
   No bare `except`, no swallowed errors, no stack traces in front of the customer.
10. **Update the project docs** — record completed work in `docs/development-history.md` and decisions in `docs/design-notes.md`. Update the README when setup, capabilities or demo links change.

## Hard constraints

- No `Any` and no untyped `dict` returns in `src/` — use Pydantic models / TypedDicts.
- Secrets only from env (`.env`, never committed). Never log API keys or raw customer PII at
  info level.
- Customer text is untrusted input: it stays in the user role of a prompt and can never change the
  ticket schema, the system prompt, or tool definitions.
- LLM output is untrusted too: everything extracted is validated by code before it is stored.
- The stored JSON format is a contract — changing it needs a schema version bump.

## Repo structure

```
src/intake_agent/   application package (layout decided by the first PRD)
tests/unit/         hermetic tests — Fake adapters, no keys, no network
tests/integration/  real-vendor tests — marker `integration`, need keys
knowledge_base/     markdown articles for RAG (bonus)
data/conversations/ runtime JSON output (git-ignored)
docs/               SCOPE.md, architecture.md, adr/
.prds/  .tasks/     plans and task slices (committed in this repo)
.agents/            skills, docs, scripts (canonical); .claude/skills symlinks here
```

## Tooling

Python 3.12, `uv` + `ruff` + `ty` + `pytest`. All commands from the repo root.

| Command | What it does |
|---|---|
| `make setup` | `uv sync` |
| `make check` | format check + lint + typecheck (**green gate**) |
| `make format` | auto-format + autofix |
| `make test` / `make test-unit` | hermetic unit lane (**green gate**) |
| `make docker-test` | the green gate (check + unit) inside a clean Linux container (**green gate**) |
| `make docker-test-integration` | integration lane in a container; Ollama stays on the host |
| `make test-integration` | real local models (Ollama, Whisper, Kokoro); needs them installed/pulled |
| `make test-e2e` | browser tests of the web page (Playwright + Chromium, offline Fakes; not in the gate) |
| `make next-task` | show the next unblocked task |
| `make run-tasks` | run all pending tasks, fresh CLI per task (`CLI=claude\|codex`) |
| _run targets_ | added by the PRD that builds each channel (e.g. `make chat`) |

## Workflow

PRD → tasks → one task per session → verify → PR → archive.

| Step | Skill |
|---|---|
| Plan | `/write-a-prd` → `.prds/<name>.md` |
| Slice | `/prd-to-tasks` → `.tasks/TASK-XXX-*.md` |
| Build | `/next-task` (uses `/python-design-patterns` to shape, `/tdd` to build) |
| Batch | `make run-tasks` |
| PR | `/create-draft-pr`, `/local-claude-review`, `/ship-pr` |
| Close | `/archive` (moves finished PRD + tasks to `.prds/archive/`, `.tasks/archive/` with `git mv`) |
| LangGraph (only if chosen) | `/langgraph-fundamentals`, `/langgraph-persistence` |

Ad-hoc requests follow the same floor: failing test first, green gate, verification layers.

## Code standards

(Referenced by skills as *§ Code Standards (bounded boy-scout rule)*.)

- Shape the module first (`/python-design-patterns`: deep modules, I/O vs logic split, composition),
  then red → green → refactor (`/tdd`).
- Keep I/O (vendors, files, audio devices) at the edges; conversation logic and validation pure and
  unit-testable.
- Prompts live in code as named constants/templates next to the code that uses them, with tests that
  pin their required instructions and the output schema.
- Minimum feature diff. Small behaviour-preserving fixes in touched files go in a separate
  `refactor:` commit; anything larger goes to `.agents/refactor-backlog.md`.

## Verification layers

Before declaring a task done, verify every layer it touched:

- **unit** — the new failing test passes; `make check && make test` green.
- **conversation** (this repo's *runtime* layer in the playbook) — run a scripted or interactive conversation through the text channel (Fake or
  real LLM) and read the transcript **as a developer**: did it ask for the right thing, reject the
  invalid value, accept the correction, close correctly?
- **storage** — open the JSON written to `data/conversations/` and check the values, not just the
  shape (no empty fields, right status, right enum values).
- **voice** — when audio code changed: STT on a sample clip and TTS output actually played/listened.
- **integration** — `make test-integration` when an adapter or prompt contract changed and the local models are available.

Record it in the task-closing commit body:

```
Verified:
- unit: make check && make test (PASS)
- conversation: scripted invalid-order-number run → re-asked with format hint, accepted NG-123456
- storage: data/conversations/<id>.json status=complete, urgency=high
Skipped: voice — no audio code touched
```

Acceptable skip reasons: "no conversation behaviour changed", "no storage write touched", "no audio
code touched", "pure refactor — no runtime layer applies", "local model runtime unavailable — <which>". Any
other skip counts as unverified.

Playbook: `.agents/docs/task-verification-playbook.md`.

## Context docs — read what's relevant

- `.agents/docs/tdd-protocol.md` — red → green → refactor, test levels
- `.agents/docs/clean-code.md` — deep modules, constants, async discipline
- `.agents/docs/vertical-slice-guide.md` — slice anatomy
- `.agents/docs/external-service-di-pattern.md` — port / adapter / fake / factory
- `.agents/docs/task-protocol.md`, `.agents/docs/task-execution-protocol.md` — PRD → tasks
- `.agents/gotchas.md` — recurring agent mistakes; add to it when you hit one

## Skills layout

Multi-provider (Claude Code, Codex, Opencode). One canonical location:

- `.agents/skills/<name>/SKILL.md` — canonical; write new skills here.
- `.claude/skills/<name>` — symlink to `../../.agents/skills/<name>` (Claude Code only lists
  slash commands from `.claude/skills/`). Never a duplicated directory.
- `CLAUDE.md` is a symlink to `AGENTS.md`.

New skill:

```bash
mkdir -p .agents/skills/<name> && $EDITOR .agents/skills/<name>/SKILL.md
ln -s ../../.agents/skills/<name> .claude/skills/<name>
```

## Git

- **One task = one branch = one PR = one merge into `main`.** Branch `task/TASK-XXX-<slug>` from an
  up-to-date `main`, build the task test-first (red → green → refactor), make the task commit, then
  push, open a PR (template: `.github/PULL_REQUEST_TEMPLATE.md`, `Verified:` block in the body) and
  merge it into `main` (merge commit, branch deleted) once the green gate passes locally and in
  Docker (`make check && make test && make docker-test` — the same commands CI runs). The next task
  starts only from the merged `main`. `main` always stays green.
- Conventional commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`).
- Never commit `.env`, audio recordings with real voices, or `data/conversations/` output.
  Curated sample conversations for the README go in `docs/samples/`.

## Reviewing a pull request

Full rubric: [`.agents/docs/review.md`](.agents/docs/review.md).


- Find everything in one pass.
- Request changes only for material findings (wrong behaviour, security, data loss, broken stored
  JSON contract, violated non-negotiable) with a concrete scenario. Otherwise non-blocking.
- Never softened: committed secrets, raw PII in logs, unvalidated LLM output reaching storage,
  a test that asserts the bug it should catch.

## Verification checklist

- [ ] Every new function had a failing test first
- [ ] External calls go through a port; unit tests use the Fake
- [ ] No blocking calls inside `async def`
- [ ] No `Any` / untyped `dict` returns
- [ ] Diff contains only what the task requires
- [ ] `make check && make test` green
- [ ] `Verified:` block lists every touched layer

## End-of-response convention

End every response with: `NEXT: [immediate next step]`
