---
name: write-a-prd
description: Create or refine a product requirements document in `.prds/` by clarifying the problem, solution, user stories, implementation decisions, testing decisions, architecture decision notes, and scope.
---

This skill will be invoked when the user wants to create a PRD. You should go through the steps below. You may skip steps only when they clearly do not apply to the requested PRD.

1. Ask the user for a long, detailed description of the problem they want to solve and any potential ideas for solutions.

2. Explore the repo to verify their assertions and understand the current state of the codebase.

3. Interview the user relentlessly about every aspect of this plan until you reach a shared understanding. Walk down each branch of the design tree, resolving dependencies between decisions one-by-one.

4. Decide the architecture for this PRD: sketch out the major modules you will need to build or modify to complete the implementation. Actively look for opportunities to extract deep modules that can be tested in isolation.

A deep module (as opposed to a shallow module) is one which encapsulates a lot of functionality in a simple, testable interface which rarely changes.

When a module wraps an external service, start from the port / adapter / fake / factory shape in `.agents/skills/python-design-patterns/SKILL.md` and record the choice as an architecture decision note (step 6). Check with the user that these modules match their expectations. Check with the user which modules they want tests written for.

5. Capture stable technical planning context. Include existing module names, ports and adapters, settings flags, data schemas, endpoints or CLI commands, public contracts, architecture patterns, prior-art tests, vendor boundaries, and verification layers when they are useful for task planning.

Do NOT turn the PRD into a brittle implementation script. Do not include exact code snippets, line-level instructions, speculative file-by-file edit plans, or instructions that assume the code will stay at a specific line number or local shape.

6. Run an architecture-decision interview whenever planning reaches an ADR-worthy decision.

ADR-worthy decisions are choices that affect module boundaries, external-service wiring (vendor and model choice), persisted data contracts, data modeling, API or CLI contracts, security or privacy posture, deployment or runtime topology, durable process rules, testing strategy, runtime verification strategy, major dependency selection, or other cross-cutting behavior future maintainers may reasonably re-litigate.

Not ADR-worthy: routine naming, formatting, obvious helper extraction, ordinary endpoint or CLI plumbing, narrow bug fixes, small local implementation details, test fixture mechanics, or decisions whose rationale is fully obvious from the nearby code.

For each ADR-worthy decision, interview the user until you can record:

- the decision
- the context and constraints that made the decision necessary
- alternatives considered and why they were rejected
- consequences, including positive and negative tradeoffs
- risks and mitigations
- confirmation evidence or checks future reviewers can use
- missing information, when the decision is unresolved

Each architecture decision note must be either `ready` or `unresolved`. Mark a note `ready` only when the user has confirmed the decision, rationale, tradeoffs, and confirmation evidence. Mark it `unresolved` when a human decision is still needed, and write the exact missing human decision in `Missing info`.

Do not create final ADR files (`docs/adr/`) during PRD writing. Store structured architecture decision notes in the PRD so archive can later create accepted ADRs only for decisions that actually ship.

7. Once you have a complete understanding of the problem, solution, technical context, implementation contract, and architecture decision notes, use the template below to write the PRD in the `.prds/` folder as `.prds/<NNN>-<short-slug>.md`. PRDs are committed in this repo.

<prd-template>

## Problem Statement

The problem that the user is facing, from the user perspective.

## Solution

The solution to the problem, from the user perspective.

## User Stories

A LONG, numbered list of user stories. Each user story should be in the format of:

1. As an <actor>, I want a <feature>, so that <benefit>

<user-story-example>
1. As a mobile bank customer, I want to see balance on my accounts, so that I can make better informed decisions about my spending
</user-story-example>

This list of user stories should be extremely extensive and cover all aspects of the feature.

## Technical Context

Stable technical context discovered during planning. Include relevant existing patterns, constraints, current behavior, public contracts, prior-art tests, module names, schema names, settings flags, vendor boundaries, and runtime or verification layers that future task executors should know.

Allowed: stable references such as module names, port names, schema names, settings flags, architecture patterns, public API/data semantics, known test files as prior art, and external-service boundaries.

Forbidden: brittle file-by-file implementation scripts, exact code snippets, line-level instructions, speculative edit sequences, or local details that task executors should rediscover from the current code.

## Implementation Contract

Stable behavior, invariants, compatibility rules, data/API semantics, edge cases, architecture constraints, and safety requirements (input validation, secrets and PII handling, graceful degradation when a dependency fails) the implementation must preserve.

Capture what must remain true after implementation. Avoid prescribing exactly how each file should be edited.

## Implementation Decisions

A list of implementation decisions that were made. This can include:

- The modules that will be built or modified
- The interfaces of those modules that will be modified
- Technical clarifications from the developer
- Non-ADR architecture choices
- Schema / persisted-data changes
- API, CLI, and port contracts
- Specific interactions

Do NOT include exact code snippets, line-level instructions, or brittle file-by-file implementation scripts. They may become outdated quickly. Prefer stable technical references and behavior contracts.

## Architecture Decision Notes

Structured notes for ADR-worthy decisions that archive can later convert into accepted ADRs if the decision ships.

Create one note per ADR-worthy decision using this shape:

### <Decision title>
Status: ready | unresolved
Archive action: create ADR if shipped | no ADR needed | needs human review

Decision:
<One or two sentences describing the choice.>

Context:
<Why this decision exists; include constraints and forces.>

Alternatives considered:
- <Alternative>: pros, cons, and why rejected.

Consequences:
- Positive: <what becomes easier>
- Negative: <what becomes harder>
- Risks: <risk and mitigation>

Confirmation:
<How future reviewers, tests, checks, docs, or runtime verification know this decision is still being followed.>

Missing info:
<Only for unresolved notes. List the exact human decision needed. Use `None` for ready notes.>

Use `ready` when the user has confirmed the decision and rationale. Use `unresolved` when planning has identified an ADR-worthy decision but the human choice is not yet made. Make unresolved human decisions explicit; do not hide them in prose.

Do not write notes for routine local implementation details that are not ADR-worthy.

## Testing Decisions

A list of testing decisions that were made. Include:

- A description of what makes a good test, such as testing external behavior instead of implementation details
- Which modules will be tested
- Prior art for the tests, such as similar test types in the codebase
- Which end-to-end scenarios prove the behavior, with Fakes in the unit lane (`make test`) and real services in the integration lane (`make test-integration`)
- The implementation must satisfy `.agents/docs/review.md` (the PR review rubric). Encode this as a standing acceptance criterion on every task generated from this PRD.

## Task Planning Notes

Suggested vertical-slice boundaries, dependency ordering, risky areas, expected verification layers, and acceptance-criteria hints for `/prd-to-tasks`.

Allowed: stable task constraints, sequencing, runtime verification expectations, cross-slice dependencies, and references to ready architecture decision notes that tasks must honor.

Forbidden: brittle file-by-file implementation scripts, exact code snippets, line-level instructions, or stale assumptions that should be checked against the current code during `/next-task` execution.

## Out of Scope

A description of the things that are out of scope for this PRD.

## Further Notes

Any further notes about the feature.

</prd-template>
