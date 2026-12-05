# Agent Mistake Tracker

Add an entry when an agent makes the same mistake twice. Review periodically:
promote recurring issues to a lint rule, a test, or an `.agents/docs/` update, then delete the entry.

Entry format:

```
### <short title> (YYYY-MM-DD)
What happened → what to do instead. Promotion target, if any.
```

## Known patterns

### Skipping /tdd or batching tests
Writing implementation first, or all tests first, produces tests of imagined behaviour. Follow `.agents/skills/tdd/SKILL.md`: one failing test → minimal code → repeat.

## Log

<!-- newest first -->
