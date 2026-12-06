# PRD 004 — Knowledge-base answers during the interview (RAG, bonus B3)

- Status: **ready for tasks** — scope set by the owner brief for TASK-019 (2026-12-06): a provided
  markdown knowledge base for Nimbus Gear, deterministic dependency-free retrieval that also runs on
  the serverless demo (no embeddings endpoint on Groq), one agent tool, evals on the local model.
- Builds on PRD 001 (tool registry slot reserved for `search_knowledge_base`) and PRD 002 (stateless
  steps: the record travels in the session token, so the new record field rides along).

## Problem Statement

The brief's bonus asks for "RAG using a provided knowledge base … knowledge of common customer
issues". Today the agent can only collect ticket fields: a customer who asks "how long do refunds
take?" mid-intake gets "the support team will follow up", and the prompt forbids anything else. There
is no knowledge base, no retrieval and no measurement of grounded answers.

## Solution

1. **The provided knowledge base**: `knowledge_base/*.md`, ~15 short articles for the fictional shop
   (shipping and tracking, delays, international, returns, refunds, exchanges, wrong item, damaged on
   arrival, warranty, care, tent pole repair, zippers, payment, account, order changes). Front matter
   (`id`, `title`, `category` = a ticket category, `tags`), plain facts, clearly fictional.
2. **Retrieval behind a small port**: `KnowledgeBase.search(query, k) -> list[Passage]`. The adapter
   is BM25 in pure Python over heading-aware chunks (one chunk per `##` section, title + tags boosted),
   light stemming and stopwords, top-k with an absolute score floor → an empty list means "no good
   match". The index is built once when the knowledge base is loaded (milliseconds for 15 articles).
3. **One agent tool**: `search_knowledge_base(query)` — one handler, one registry entry. It returns
   passages (article id, title, section, text) and never changes the ticket. The prompt: use it for
   policy / how-to questions, answer in one or two sentences only from the passages, name the article
   title, never invent policy or promise an outcome for this order, then go back to the missing field.
4. **Record**: additive `kb_lookups: [{turn, query, article_ids, top_score}]` (schema stays v1, like
   every PRD 001 addition).
5. **Evals**: a `knowledge` suite — retrieval hit@1 / hit@3 / no-match on a labelled question set
   (deterministic, no model) and conversations with a policy question mid-intake (ticket still
   completes, expected article retrieved, title cited, no number the passages don't state).

## User stories

1. As a customer, mid-intake I ask "how long do refunds take?" and get a short answer from the shop's
   own article, with its name, then the agent asks for the detail it still needs.
2. As a customer, I ask something the knowledge base doesn't cover and the agent says it doesn't have
   that information and the support team will follow up — it doesn't guess.
3. As a customer, asking a question doesn't use up my attempts for the field being asked for.
4. As a customer who asks a question instead of confirming the read-back, I hear the answer and then
   the read-back again (the confirmation gate is unchanged).
5. As the support team, the record shows which articles were consulted and when.
6. As the owner, retrieval quality and grounding are numbers in the eval report, not anecdotes.
7. As the owner, a broken knowledge-base folder stops startup with a labelled message, not mid-call.

## Implementation contract

1. `KnowledgeBase` is a Protocol (`search(query, k) -> list[Passage]`); the BM25 adapter lives behind
   it; only the composition root loads the folder (`INTAKE_KNOWLEDGE_DIR`, default `knowledge_base`).
2. The tool handler is pure (in-memory index, no I/O) and returns the state unchanged.
3. Retrieval is deterministic: same folder + same query → same passages and scores.
4. The search query is model-written and untrusted: a missing / empty / over-long query is a
   malformed tool call (tool error naming the fix); passages are our content (tool role).
5. Turns with a lookup don't count as re-asks of the asked field; the 20-turn cap still bounds a
   conversation of only questions. Intake caps, confirmation gate and code-written lines unchanged.
6. When code reads the ticket back on the same turn as a knowledge-base answer, the answer is said
   first, then the read-back (the read-back stays the last thing the customer hears).
7. The offline unscripted Fake model answers a question (a message ending in "?") through the tool.

## Error matrix (additions)

| Failure | Customer sees | Record / response |
|---|---|---|
| Knowledge folder missing / empty / unreadable at startup | `Cannot start: Knowledge base … (INTAKE_KNOWLEDGE_DIR=…)` + the fix | nothing written, exit 2 |
| Article with bad front matter (missing key, unknown category, duplicate id, bad tags) | `Cannot start: Knowledge base article knowledge_base/x.md: …` | nothing written, exit 2 |
| Search fails at runtime (a future remote retriever) | model gets a tool error; says it can't look that up now, support will follow up | `errors[]` stage `knowledge`, kind `knowledge_search_failed` |
| Model sends an empty / missing / too long query | normal reply (the model retries or answers) | `errors[]` stage `llm`, kind `malformed_tool_call` |
| No passage above the score floor | "I don't have that information; the support team will follow up" (model, from the tool's `found: false`) | `kb_lookups[]` entry with `article_ids: []` |

## ADR notes

- **K. BM25 over embeddings for the provided knowledge base.** Deterministic, no dependency, no
  vendor call, runs on the Vercel function (Groq has no embeddings endpoint); 15 articles with tags
  make lexical retrieval enough (measured hit@1 / hit@3 in the eval). An embedding retriever is an
  improvement behind the same port. Ready.
- **L. Grounding by prompt + measurement, not by a reply guard.** The prompt restricts answers to the
  returned passages and asks for the title; the eval measures citation and invented numbers per reply.
  A regex guard on "policy-like" replies would misfire on order numbers and drop real answers. Ready.

## Slices

- TASK-019 Knowledge base + BM25 retrieval + `search_knowledge_base` tool + record field + knowledge
  eval suite (one slice: the tool is useless without the articles, and the suite is how it is judged)
