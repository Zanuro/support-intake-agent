# Vertical Slice Guide

## Core principle
Every task = a narrow, complete path through all the layers it needs. Group code by feature (business action), not by technical layer.

The concrete module layout is decided per PRD and recorded in `docs/architecture.md` / `docs/adr/`. This guide covers how slices are cut and how they share code; the shapes inside a slice live in `.agents/skills/python-design-patterns/SKILL.md`.

## Tracer bullet first
The first slice of a PRD is the thinnest end-to-end path that runs through the real entry point (one input in → one meaningful output out). Later slices add breadth, edge cases, and polish.

## What a slice contains
Only what its business action needs, typically:

- data models for its inputs/outputs,
- the use case (business rules),
- any adapters it needs to reach the outside world (behind a port + Fake when the PRD calls for it),
- the wiring (factory) and the entry-point hook (CLI command, route, handler),
- its tests.

Prefer flat files. Needing a subfolder inside a slice is a granularity signal — you probably have two slices.

## Composition at the edge, constructors below
The entry point (CLI `main`, HTTP route, worker) obtains a fully wired use case from a factory. Below the entry point, everything is constructor injection: the use case receives its collaborators in `__init__`, adapters receive their clients in `__init__`. No factory imports and no settings reads below the edge.

```python
# factory — composition root
def make_checkout(settings: Settings) -> Checkout:
    return Checkout(make_payment_gateway(settings), JsonOrderRepository(settings.data_dir))

# entry point — resolves the use case once, then just calls it
def main() -> None:
    checkout = make_checkout(Settings())
    ...

# test — same seam, Fake injected, zero patching
checkout = Checkout(FakePaymentGateway(), JsonOrderRepository(tmp_path))
```

## New features add code
Prefer new modules over modifying shared code. Changing a shared module or a public contract is a PRD-level decision.

## Three-tier sharing rule

Before moving code into a shared module, ask:
1. **Infrastructure or business logic?** Infrastructure (settings, logging, external-service wrappers) may be shared. Business logic stays in its slice.
2. **How often does it change?** Rarely → shareable. Every iteration → keep it in the slice.
3. **If I delete this feature, should this code go with it?** Yes → it belongs to the slice.

- **Tier 1 — shared infrastructure:** settings, logging, external-service ports/adapters used by several slices.
- **Tier 2 — same-entity sharing:** when 3+ slices of the same entity share logic, extract a flat sibling module.
- **Tier 3 — duplicate until the third copy.** Two copies across different slices is fine.

## Slice boundaries
- Other slices interact only via public exports (`__init__.py`). Never import another slice's internal modules.
- No pass-through functions.
- No shared module as a dumping ground. If unsure, leave the code in the slice and revisit later.

## Slice granularity
Map slices to business actions (commands/queries), not to files or technical layers. One entry point may involve several slices; each slice encapsulates one coherent action.
