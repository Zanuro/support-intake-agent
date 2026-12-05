---
name: python-design-patterns
description: Design playbook for Python code in this repo — the "where does this code go" decision tree, deep modules, KISS, SRP, rule of three, composition over inheritance, the recommended port / adapter / fake / factory shape for slices that wrap an external service, and the conformance checklist. Use this skill when designing a new module, service, or component, when deciding where a piece of code goes, when refactoring a God class or oversized module, when deciding whether to add an abstraction or live with duplication, when evaluating code for structural issues like tight coupling or leaked business logic, or when running the conformance checklist against files a task touches.
---

# Design Playbook

How to shape code, independent of what the code does. The concrete module map of this repo is not defined here — it is decided per PRD (Architecture Decision Notes) and recorded in `docs/architecture.md` and `docs/adr/`. This file defines the principles and the recommended shapes those decisions draw from. Each rule below has this file as its single home — other docs point here rather than copying.

## The vocabulary

> **A port is what the domain needs. An adapter is anything that provides it (vendor SDK wrapper, database or file repository, Fake — all adapters). A factory picks and wires adapters. Models are the data shapes.**

| Term | What it is | Hexagonal-architecture term |
|---|---|---|
| **edge** | Entry point: CLI, HTTP router, worker, UI loop. Parses input, calls the use case, renders output. No business rules. | Primary (driving) adapter |
| **models** | Typed data shapes (Pydantic / dataclasses): inputs, outputs, domain values. | DTOs / domain values |
| **domain** | Use cases — the business rules. A class or function receiving its collaborators as arguments. Imports only ports and models. | The hexagon's inside |
| **port** | Protocol describing what the domain needs, in domain vocabulary. Zero vendor imports. | Secondary (driven) port |
| **adapter** | Anything implementing a port: vendor SDK wrapper, repository, Fake. | Secondary (driven) adapter |
| **factory** | Composition root: constructs and wires adapters into the use case. Zero business behavior. | Composition root |

Settled clarifications:

- **Factory = composition root** (Seemann, *Dependency Injection: Principles, Practices, Patterns*), not the strict GoF sense. Closest Python precedent: Cosmic Python's `bootstrap.py`.
- **Domain = use case.** Business rules live in code you can unit-test — not in edges, not in adapters, not only in an LLM prompt.
- **The driving port is not reified.** The use case's public surface IS the entry point. Never write a single-implementation service Protocol.
- **Fakes are adapters.** A Fake implements the same port as the real adapter and lives beside it (Fowler, *Mocks Aren't Stubs*).
- **Factory litmus test:** if a factory contains an `if` that isn't adapter selection, business logic has leaked.

## Recommended shape when a slice wraps an external service

When a PRD introduces a dependency on something outside the process (LLM, speech, payments, email, a third-party API, a database), the recommended shape is **port / adapter / fake / factory**. Whether to use it, and where the files live, is decided in the PRD — this is the default to start from, not a mandatory layout.

```
<slice>/
    port.py      # Protocol in domain vocabulary, zero vendor imports
    adapter.py   # real vendor implementation (retries, error translation, parsing)
    fake.py      # deterministic in-memory implementation for tests and offline runs
    factory.py   # picks real vs fake from settings; the only place that does
```

Small slices may merge files (`port` at the top of the domain module, `factory` at the bottom of the adapter module). The merge direction is one-way: adapter or factory code never merges into the domain module. Details and an example: `.agents/docs/external-service-di-pattern.md`.

### The port is earned

A port + Fake is earned when the unit lane must run the code **without network, keys, or slow/expensive I/O**, or when there is real branching logic worth exercising against a Fake. Thin, local, deterministic code (a pure validator, a repository writing under a directory a test can point at `tmp_path`) stays a concrete class with no port; tests use the real thing. Promotion is one-directional and cheap — add the port **when the need arrives**; never start abstract speculatively.

### Invariants (when the pattern is used)

1. **Domain imports only ports and models.** Never adapters, factories, vendor SDKs, or environment reads.
2. **Adapters are constructed only inside factory functions (`get_*` / `make_*`) or tests.** "Which adapter?" has a single auditable answer.
3. **Real-vs-fake selection from settings lives only in the factory.** Unit tests inject Fakes by constructor.
4. **Lifecycle:** pooled clients (HTTP sessions, SDK clients) are built once and reused — not per call.
5. **Ports are Protocols.** ABCs are banned. A port exists only when a Fake or a second implementation consumes it.

## Folder rules — prefer flat

Prefer flat modules. Needing a subfolder inside a slice is usually a granularity signal: you have two slices — split by business action, not by adding `services/`, `utils/`, `helpers/`. Content fan-outs (one file per prompt, template, fixture, document) are fine.

## Where does this code go — decision tree

```
The code I'm writing…
├─ parses input from the outside world / renders output (CLI, HTTP, UI, audio I/O)?
│     → the edge
├─ is a business rule, a decision, or orchestration of collaborators?
│     → domain (only ports + models imported)
├─ talks to a vendor, network, database, filesystem?
│     → an adapter behind a port — or a concrete class for thin local I/O
├─ chooses or wires adapters?
│     → factory (get_*/make_* functions)
├─ is a data shape?
│     → models
├─ names something the domain needs from infrastructure?
│     → port (Protocol, domain vocabulary)
└─ is needed by a SECOND slice?
   ├─ an external-service wrapper → promote to a shared package (decide in the PRD)
   └─ business logic shared by exactly two slices
         → duplicate it; extract at the third copy (rule of three)
```

When unsure, keep the code where it is used and revisit later.

## Conformance checklist

Run these binary checks against every file a task touches. This is the checklist's single home.

1. **Matches the PRD's architecture:** the touched code follows the ready Architecture Decision Notes / ADRs that govern it?
2. **Domain purity:** business rules import no vendor SDKs, adapters, factories, or env reads?
3. **Construction sites:** adapters are constructed only in factory functions or tests?
4. **Factory litmus:** every `if` in a factory is adapter selection — no business logic in wiring?
5. **Ports are Protocols:** no ABCs; no single-implementation driving Protocols; every port has a Fake or second implementation?
6. **Fakes, not patches:** code behind a port is tested by constructor-injecting a Fake (zero `mock.patch` of your own code)?
7. **Isolation:** no imports of another slice's internal modules — only its public exports?
8. **Async discipline:** no blocking calls inside `async def` (`.agents/docs/clean-code.md` § Async discipline)?
9. **Depth:** functions ≤ ~30 lines (§ Function size); small interface hiding complexity, not pass-throughs?
10. **Typed boundaries:** typed models at every boundary; no `Any`, no untyped `dict` returns?
11. **Untrusted output is validated:** anything parsed from outside (user input, vendor/LLM responses, files) is validated into a typed model, with a defined recovery path on failure — never a crash, never a silently-accepted bad value?

How to handle a failed check — fix in scope versus log to `.agents/refactor-backlog.md` — is governed by AGENTS.md § Code Standards (bounded boy-scout rule).

## Deep modules

From Ousterhout, *A Philosophy of Software Design*: a **deep module** has a small interface hiding lots of implementation. A **shallow module** has a large interface over little implementation — avoid.

```
┌─────────────────────┐
│   Small Interface   │  ← few methods, simple params
├─────────────────────┤
│ Deep Implementation │  ← complexity hidden inside
└─────────────────────┘
```

```python
# BAD — shallow: tiny functions the caller must sequence correctly
def load_raw(id): ...
def drop_invalid(rows): ...
def apply_limit(rows, limit): ...
def to_output(rows): ...

# GOOD — deep: one call, complexity hidden inside
def get_report(id: str, limit: int) -> Report:
    """Loads, filters, limits and formats internally."""
```

- **Depth check:** before splitting, ask "am I creating a simpler interface or just moving code?" If the sub-functions only make sense called in sequence, keep them together.
- **Ports are the textbook deep module:** a small Protocol in front of a large adapter. Resist adding port methods speculatively.
- **Small surface area:** fewer methods = fewer tests; fewer parameters = simpler setup.
- **YAGNI:** only what the current task requires.

## Core principles

### KISS

Choose the simplest solution that works; complexity must be justified by a concrete requirement.

```python
# Over-engineered: registry-decorator ceremony
class FormatterRegistry:
    _formatters: dict[str, type[Formatter]] = {}
    @classmethod
    def register(cls, name: str): ...

# Simple: a dictionary
FORMATTERS = {"json": JsonFormatter, "csv": CsvFormatter}
```

If you need a comment to explain *what* (not *why*), the code is too clever.

### Single Responsibility

Each unit has one reason to change. "Reason to change" test: list every change that could require editing a class. Items from different concerns (I/O AND business rules AND formatting) → split. All from one concern → it may be an appropriately deep module; leave it.

### Composition over inheritance

Build behavior by combining objects. The use case receives its collaborators through `__init__`; tests pass Fakes through the same constructor.

```python
class Notifier:
    def __init__(self, sender: MessageSender, clock: Clock) -> None:
        self._sender = sender
        self._clock = clock

# factory — production wiring
def make_notifier(settings: Settings) -> Notifier:
    return Notifier(make_sender(settings), SystemClock())

# test — same seam, zero patching
notifier = Notifier(FakeSender(), FixedClock(at=NOON))
```

Keep composition shallow (2–3 levels). A constructor with 7+ parameters signals too many responsibilities — split the class.

### Rule of three

Wait until the third instance before abstracting. Exception: duplication already diverging dangerously (one copy fixed, the other not) gets extracted immediately with a test over the shared behavior.

### Function size

If a function exceeds **~30 lines**, it likely has multiple responsibilities — split by responsibility, not by line count. Counterweight: 20 lines with a clean interface beats four five-line pass-through functions.

## Troubleshooting

**A module wants a subfolder or a `utils.py`.** Granularity signal — split into two flat slices.

**Two slices need the same business logic.** Duplicate it (rule of three). At the third copy, extract.

**The factory keeps growing.** Apply the litmus test: any `if` that isn't adapter selection means logic must move to the domain or an adapter.

**Constructor has 7+ parameters.** Split the class first.

**Tempted to write an ABC or a Protocol for the use case itself.** Don't. Tests construct the use case directly with Fake ports.

**Tempted to enforce a business rule only in a prompt or config.** A rule that only lives there is untested. Enforce it in code; let the prompt/config express it.

## Related docs

- `.agents/docs/vertical-slice-guide.md` — slice boundaries, sharing tiers
- `.agents/docs/external-service-di-pattern.md` — the port/adapter/fake/factory pattern in detail
- `.agents/docs/clean-code.md` — naming, collections, constants, error handling, async discipline
- `.agents/skills/tdd/SKILL.md` — red→green→refactor with Fakes by constructor
