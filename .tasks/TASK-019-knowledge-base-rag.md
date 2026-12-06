# Knowledge-base answers during the interview (RAG)

## Parent PRD
../.prds/004-knowledge-base-rag.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The provided knowledge base (`knowledge_base/*.md`, ~15 fictional Nimbus Gear articles with front matter), a `KnowledgeBase` port with a pure-Python BM25 adapter over heading-aware chunks (`src/intake_agent/knowledge/`), a `search_knowledge_base(query)` agent tool (one handler + one registry entry), prompt rules for grounded, cited answers, an additive `kb_lookups[]` record field, and a `knowledge` eval suite (retrieval hit@1/hit@3 + conversations with a question mid-intake). Loaded in `factory.py` from `INTAKE_KNOWLEDGE_DIR`; a bad folder or article stops startup with a labelled message.

## Acceptance criteria
- [x] Articles: 12–15 markdown files, front matter `id` (= file stem), `title`, `category` (a ticket category), `tags`; plain fictional facts; a loader test proves every committed article loads and none trips the reply guards (`claims_submitted`, `imitates_read_back`)
- [x] Loader errors, each failing-first: missing / empty folder, unreadable file, no or broken front matter, missing key, unknown category, duplicate id, id ≠ file stem → `KnowledgeBaseError` naming the file and the problem; the factory turns it into `Cannot start:` (exit 2)
- [x] BM25: deterministic; stemming equivalence classes (refund/refunds/refunded…); title + tag boost; heading-aware chunks; top-k; score floor → `[]` for off-topic queries; empty index → `[]`
- [x] Tool: `search_knowledge_base(query)` returns passages with article id + title + section + text, or `found: false`; the ticket state is unchanged; empty / missing / over-long query → malformed tool call; a search failure → tool error + `errors[]` stage `knowledge`, kind `knowledge_search_failed`
- [x] Prompt (`intake-v6`): use the tool for policy / how-to questions; answer briefly only from the passages; name the article; never invent policy or promise an outcome; then ask for the missing field; the nudge mentions the tool
- [x] Re-asks: a turn with a lookup doesn't count against the asked field; turn cap unchanged
- [x] A knowledge answer given on a turn that ends in a read-back is said before the read-back
- [x] Record: `kb_lookups: [{turn, query, article_ids, top_score}]`, additive, schema stays v1
- [x] Offline unscripted Fake: a message ending in "?" goes through the tool and the reply names the top article, then re-asks the field
- [x] Evals: `evals/datasets/knowledge.json` (≥ 12 labelled questions incl. off-topic, 3 conversations) and `make eval SUITE=knowledge` reporting hit@1, hit@3, no-match, completion, lookup, citation and invented-number rates; scenario `kb_question_mid_intake` in `scenarios_messy.json` (eval-only, like the other model-sensitive variants) with a new `looked_up` expectation
- [x] Measured on the local model only (qwen3:8b): scenario N=3 text, knowledge suite; numbers in README
- [x] Follow ADR-K (BM25 over embeddings, behind the port) and ADR-L (grounding by prompt + measurement)
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale; Error handling rows, Requirements coverage, `docs/SCOPE.md` B3, `docs/architecture.md` component diagram
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [x] `make check && make test` green locally **and** `make docker-test` green
- [x] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: the agent tests use a `FakeKnowledgeBase`; retrieval tests use small in-memory articles and the committed folder (pure, no network).
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-017

## Outcome (2026-12-06)
- 15 articles, BM25 (K1 1.2, B 0.75, title + tags ×2, floor 3.0), `search_knowledge_base`, prompt `intake-v6`, `kb_lookups[]`, `knowledge` eval suite, `kb_question_mid_intake` (eval-only).
- qwen3:8b, M3 Pro: retrieval hit@1 21/22, hit@3 22/22, no-match 5/6; knowledge conversations N=3: completed 9/9, looked up 9/9, cited 9/9, no invented number 9/9; `kb_question_mid_intake` 3/3; gate scenarios N=3 text 18/18 (merge base 18/18).
- Regression found and fixed on the way: the fourth tool made the model drop the description from a multi-field message (`invalid_then_valid_order_number` 4/9) and infer an urgency it then wouldn't correct while confirming (`correction_after_read_back`). Fixed with a description hint in the brief's next step and the tool nudge while confirming (README improvements 1 and 2), each A/B-tested by replaying the failing turn.
- Deferred (README Known issues / improvement 12): embedding or hybrid retriever, a held-out question set, a numeric-claim reply guard, answering a question sent with the last value when the model saves and searches in separate responses.

## Rebase onto TASK-015/018/020 (2026-12-06)
- Conflicts resolved keeping both features. `end_turn(model_busy=, answered_question=)` both excuse a re-ask. `TurnOutcome` carries `model_busy` and `lookups` / `kb_answer`. `_Turn(state, tools, language)`. The stateless FakeChatModel searches a "?" message and asks for the brief's first missing field. `make_session_runner(..., knowledge=)` is used by the terminal and the web.
- Web: the knowledge base is indexed once per instance in `web/composition.py`; a broken one makes the demo unavailable (503 health). `.vercelignore` keeps `knowledge_base/`; `vercel.json` has `includeFiles`; the default folder falls back to the working directory. A test proves the hosted request offers `search_knowledge_base`. `SessionView.sources` and the `kb_lookups[].titles` field feed a "Sources: …" note on the page.
- es/pt brief: "write search_knowledge_base queries in English, then answer in <language>". Measured: a Spanish query found nothing in the English articles.
- Re-measured, local qwen3:8b only: gate N=3 text 18/18; `kb_question_mid_intake` 3/3; knowledge suite 9/9 on every rate. es/pt scenarios 14/18 (TASK-018: 16/18; `es_several_fields_first_turn` 0/3 is also 0/8 in replays without the TASK-019 changes). Integration lane 7/8 (voice correction 0/1; rerun 2/3, see README Known issues).
