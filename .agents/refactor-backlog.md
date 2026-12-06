# Refactor Backlog

Findings too big for the bounded boy-scout rule (`AGENTS.md` § Code Standards) land here instead of being fixed opportunistically. Each entry names the file or slice, the violation (conformance checklist item where applicable — `.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), and an estimated scope. Entries graduate into PRDs via `/write-a-prd`; they are never picked up as drive-by fixes inside unrelated tasks.

Entry format: `- **<file or slice>** — <violation> — scope: <estimate>`

## Entries

- **src/intake_agent/evals/{speech,conversation,summary,safety,harness}.py** — checklist 9 (function size): the suite runners and metric builders run 37–57 lines, mostly declarative `Metric(...)` / `share(...)` lists and one `match` dispatch in `harness._suite`; a small `MetricSpec` table could shorten them — scope: ~1 h, no behaviour change (TASK-010)
- **src/intake_agent/web/composition.py** `services_from_settings` — checklist 9 (function size): ~45 lines because `open_runner` and `health` are closures over the settings; a small `HostedWeb(settings, transport)` class with those two methods would read flatter — scope: ~30 min, no behaviour change (TASK-015)
