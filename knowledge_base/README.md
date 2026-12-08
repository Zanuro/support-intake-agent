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
tags: [refund, money back] # extra search words, boosted like the title
titles: [Política de reembolso, Política de reembolsos]  # optional: the title as a Spanish / Portuguese reply names it
---
# Refund policy

Intro paragraph.

## A section heading

Plain facts. Each `##` section is searched as its own passage.
```
