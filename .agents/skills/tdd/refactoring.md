# Refactor Candidates

After each TDD cycle (when GREEN), check for:

- **Duplication**: Extract common logic into functions or classes.
- **Long Methods**: Break them down into smaller pieces (even if private).
- **Shallow Modules**: Can you hide more implementation details?
- **Feature Envy**: Is a method using more from another class than its own?
- **Primitive Obsession**: Should these primitives (strings/ints) be a "Value Object" (e.g., `EmailAddress`, `Money`)?
- **Clarity**: Does the code explain *why* it's doing what it's doing?
- **Conformance**: Run the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist) on the files this cycle touched. Fix-vs-defer is governed by the bounded boy-scout rule in `AGENTS.md` § Code Standards (deferrals → `.agents/refactor-backlog.md`).

**Rule**: Never refactor while tests are failing (RED). Always get to GREEN first.
