# Recorded demo: a returning customer (memory across sessions on video)

## Parent PRD
../.prds/005-cross-session-memory.md (shown through the recorded demo of ../.prds/002-hosted-web-demo.md)

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The recorded demo (`make demo` → `public/demo/`) showed three voice conversations but not bonus B4. Add a
fourth: the customer of conversation 1 calls back with the same order number and email, hears the earlier
ticket and what it was about, says it is the same issue, and the new ticket is linked to the earlier one.
Recorded the same way (local stack, macOS `say`, kept only when code checks show the outcome).

## Acceptance criteria
- [x] The demo recorder runs every conversation with JSON-file memory in its own folder (`<attempt>/memory`, wiped per attempt, so every `make demo` starts blank); its keys use a fixed demo secret, never one from `.env`, and never `data/memory/`
- [x] A returning conversation (`returns_after` in `conversations.json`) starts each attempt from a copy of the memory the earlier conversation's kept run left: a discarded attempt (earlier or returning) never leaves a stale note another attempt can recall
- [x] Redoing the earlier conversation (`make demo ONLY=happy_path`) redoes the returning one too; an earlier kept run without a memory folder is a labelled failure naming the fix (exit 1)
- [x] Outcome checks in code (`demo/spec.judge` with the earlier kept record): that conversation recalled (not another), its ticket said with its issue line, `recall.same_issue is True`, `related_ticket_ids == [earlier ticket]`, `previous_conversation_ids == [earlier conversation]`, plus the scenario checks (complete, values, recalled, linked)
- [x] Happy path now gives an email too (the issue line is only said when the email matches, TASK-024)
- [x] The frame panel shows "Earlier ticket" from the agent turn that says the recall, a "memory: recalled…" note on that turn, and "linked, same issue" + a note once the answer is read
- [x] The page names the earlier ticket a record was linked to and says memory starts blank per recording
- [x] `make demo` regenerated: 4 conversations, video under 10 MB, records and page updated
- [x] README (Demo, Progress row 027, Key design decision), progress.txt
- [x] `make check && make test` green locally **and** `make docker-test` green

## Testing approach
Red-green per pure part: spec (`returns_after` order, the return checks), timeline (memory row and notes),
recorder (each attempt's `memory_from`, `fresh_memory`), CLI (`chosen` adds the returning conversation, the
earlier kept memory is handed on, a kept run without memory fails labelled), page (linked ticket). The
script was dry-run first through the scenarios CLI (text 2/2, voice 2/2) after a Whisper probe of the
spoken email (see progress.txt).
