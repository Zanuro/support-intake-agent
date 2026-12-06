# Knowledge-base answers during the interview (RAG)

## Parent PRD
../.prds/004-knowledge-base-rag.md

## Status
- [ ] Todo
- [x] In Progress
- [ ] Done

## What to build
The provided knowledge base (`knowledge_base/*.md`, ~15 fictional Nimbus Gear articles with front matter), a `KnowledgeBase` port with a pure-Python BM25 adapter over heading-aware chunks (`src/intake_agent/knowledge/`), a `search_knowledge_base(query)` agent tool (one handler + one registry entry), prompt rules for grounded, cited answers, an additive `kb_lookups[]` record field, and a `knowledge` eval suite (retrieval hit@1/hit@3 + conversations with a question mid-intake). Loaded in `factory.py` from `INTAKE_KNOWLEDGE_DIR`; a bad folder or article stops startup with a labelled message.

## Acceptance criteria
- [ ] Articles: 12–15 markdown files, front matter `id` (= file stem), `title`, `category` (a ticket category), `tags`; plain fictional facts; a loader test proves every committed article loads and none trips the reply guards (`claims_submitted`, `imitates_read_back`)
- [ ] Loader errors, each failing-first: missing / empty folder, unreadable file, no or broken front matter, missing key, unknown category, duplicate id, id ≠ file stem → `KnowledgeBaseError` naming the file and the problem; the factory turns it into `Cannot start:` (exit 2)
- [ ] BM25: deterministic; stemming equivalence classes (refund/refunds/refunded…); title + tag boost; heading-aware chunks; top-k; score floor → `[]` for off-topic queries; empty index → `[]`
- [ ] Tool: `search_knowledge_base(query)` returns passages with article id + title + section + text, or `found: false`; the ticket state is unchanged; empty / missing / over-long query → malformed tool call; a search failure → tool error + `errors[]` stage `knowledge`, kind `knowledge_search_failed`
- [ ] Prompt (`intake-v6`): use the tool for policy / how-to questions; answer briefly only from the passages; name the article; never invent policy or promise an outcome; then ask for the missing field; the nudge mentions the tool
- [ ] Re-asks: a turn with a lookup doesn't count against the asked field; turn cap unchanged
- [ ] A knowledge answer given on a turn that ends in a read-back is said before the read-back
- [ ] Record: `kb_lookups: [{turn, query, article_ids, top_score}]`, additive, schema stays v1
- [ ] Offline unscripted Fake: a message ending in "?" goes through the tool and the reply names the top article, then re-asks the field
- [ ] Evals: `evals/datasets/knowledge.json` (≥ 12 labelled questions incl. off-topic, 3 conversations) and `make eval SUITE=knowledge` reporting hit@1, hit@3, no-match, completion, lookup, citation and invented-number rates; scenario `kb_question_mid_intake` in `scenarios_messy.json` (eval-only, like the other model-sensitive variants) with a new `looked_up` expectation
- [ ] Measured on the local model only (qwen3:8b): scenario N=3 text, knowledge suite; numbers in README
- [ ] Follow ADR-K (BM25 over embeddings, behind the port) and ADR-L (grounding by prompt + measurement)
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale; Error handling rows, Requirements coverage, `docs/SCOPE.md` B3, `docs/architecture.md` component diagram
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [ ] `make check && make test` green locally **and** `make docker-test` green
- [ ] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: the agent tests use a `FakeKnowledgeBase`; retrieval tests use small in-memory articles and the committed folder (pure, no network).
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-017
