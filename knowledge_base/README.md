# Nimbus Gear knowledge base (fictional)

Sample support articles for **Nimbus Gear**, a fictional online outdoor-equipment shop. Every policy,
number and procedure here is invented for this demo; none describes a real company.

The agent searches these files with `search_knowledge_base` (BM25, `src/intake_agent/knowledge/`).
One article per file; this README is not loaded. Format:

```markdown
---
id: refund-policy          # must equal the file name without .md
title: Refund policy       # the agent names the article by this title
category: return_refund    # the ticket category it relates to (or other)
tags: [refund, money back] # extra search words, boosted like the title; add Spanish and Portuguese ones too, without small words (de, el, un, mi): they become search terms
titles: [Política de reembolso, Política de reembolsos]  # optional: the title as a Spanish / Portuguese reply names it
facts: [3 business days = inspection, inspección; 5 to 10 business days = bank, banco]  # optional: numbers that depend on a case, with the case's words
---
# Refund policy

Intro paragraph.

## A section heading

Plain facts. Each `##` section is searched as its own passage.
```

`facts` (optional): when an article gives different numbers for different cases, list each
number with the words a reply may name its case by, in English, Spanish and Portuguese. A policy
answer that gives one case's number to another case is sent back to the model, then replaced by
"I don't have that information" (TASK-055).
