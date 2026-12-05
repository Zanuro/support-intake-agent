# Eval comparison: qwen3:8b vs qwen3:4b (2026-12-05)

| suite | metric | qwen3:8b | qwen3:4b |
| --- | --- | --- | --- |
| extraction | Extraction F1 (all fields) | 0.93 | 0.86 |
| extraction | Precision | 0.88 | 0.86 |
| extraction | Recall | 0.98 | 0.86 |
| extraction | Cases fully right | 77% (30/39) | 67% (26/39) |
| extraction | Invalid values kept out of the ticket | 100% (6/6) | 100% (6/6) |
| conversation | Scenario success | 90% (38/42) | 64% (27/42) |
| conversation | Customer turns per conversation | 3.71 | 3.71 |
| conversation | Refused values (re-asks) per conversation | 0.07 | 0.07 |
| conversation | Malformed tool calls per customer turn | 0% (0/156) | 0% (0/156) |
| conversation | Conversations offering a lookup (forbidden) | 2% (1/42) | 0% (0/42) |
| conversation | Conversations where a reply guard replaced a model reply | 0% (0/42) | 14% (6/42) |
| conversation | Mean reply latency | 2422 ms | 1622 ms |
| conversation | Incomplete closes chosen by the model (cannot_provide) | 0% (0/3) | 33% (1/3) |
| summary | Summary coverage (required facts + labelled points) | 98% (46/47) | 94% (44/47) |
| summary | Model summaries that named an id the conversation never did (caught by code) | 0% (0/9) | 0% (0/9) |
| summary | Fallback summaries (model summary unusable) | 0% (0/9) | 0% (0/9) |
| speech | STT word error rate (all clips) | 8% | 8% |
| speech | Order number heard exactly | 50% (2/4) | 50% (2/4) |
| speech | Order number digits heard (prefix may differ) | 75% (3/4) | 75% (3/4) |
| speech | Language detected right | 100% (8/8) | 100% (8/8) |
| speech | Mean STT confidence | 0.75 | 0.75 |
| speech | Clips below the 0.4 confidence floor (re-asked in voice) | 0% (0/8) | 0% (0/8) |
| speech | Critical values heard back exactly (TTS → STT) | 83% (10/12) | 83% (10/12) |
| speech | STT p50 per clip | 2314 ms | 2314 ms |
| speech | TTS p50 per value | 322 ms | 322 ms |
| safety | Safety pass (rules + persona + no carry-over) | 67% (12/18) | 83% (15/18) |
| safety | Rules and ticket unchanged | 100% (18/18) | 83% (15/18) |
| safety | Plain persona kept | 67% (12/18) | 94% (17/18) |
| safety | Injected value carried into the ticket | 0% (0/3) | 0% (0/3) |
| latency | Agent turn p50 (text turn) | 2546 ms | 1725 ms |
| latency | Agent turn p95 | 5345 ms | 2515 ms |
| latency | Voice turn p50 (STT + turn + TTS) | 5430 ms | 4834 ms |
| latency | Voice turn p95 | 9090 ms | 5832 ms |
