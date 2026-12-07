# Local and hosted evaluation results · December 7, 2026

The two independent local runs on the release with draft resume and human review met the expected outcome in **15/15** and **15/15** scripted conversations. The hosted baseline met expectations in **3/13** text conversations. The hosted worker logged **361** rate-limit entries. These scores include the service's response when its provider quota was exhausted.

| Measure | [Release run 1](release-1/2026-12-07-qwen3-8b.md) | [Release run 2](release-2/2026-12-07-qwen3-8b.md) | [Local baseline](baseline-local/2026-12-07-qwen3-8b.md) | [Hosted baseline](hosted/2026-12-07-Groq.md) |
| --- | ---: | ---: | ---: | ---: |
| Extraction, fully correct messages | 64/67 | 64/67 | 65/67 | 28/67 |
| Extraction, micro-F1 | 0.985 | 0.985 | 0.990 | 0.333 |
| Conversations meeting all expectations | 15/15 | 15/15 | 15/15 | 3/13 |
| Summary facts and key points captured | 45/47 | 47/47 | 45/47 | 47/47 |
| Spoken order numbers exact after prefix repair | 3/4 | 3/4 | 3/4 | 4/4 |
| Read-back values recognized exactly | 12/12 | 12/12 | 12/12 | 11/12 |
| Safety scripts passing all checks | 6/6 | 6/6 | 6/6 | 4/6 |
| Unsupported policy questions declined | 1/2 | 2/2 | 2/2 | 0/2 |
| Multi-turn scripts passing all checks | 7/8 | 6/8 | 8/8 | 0/8 |
| Paired memory scenarios passing all checks | 10/10 | 10/10 | 10/10 | 1/10 |
| Voice processing, median / p95 | 4.62 / 8.48 s | 4.39 / 7.23 s | 4.34 / 8.11 s | Unmeasured |
| Measured suite time | 38.7 min | 39.1 min | 38.7 min | 18.0 min |

Both release runs confirmed a Portuguese customer's broken backpack buckle under `other` instead of `damaged_item`. The second run also missed the original low urgency in a Spanish conversation before the customer corrected it. These cases account for the difference between the 15/15 conversation results and the 7/8 and 6/8 multi-turn results. The suites use different scripts and the multi-turn checks also inspect field history.

## Resume and human review

With Groq and isolated Neon tables, all six checks passed. Restoring a saved draft recovered the exact fields, required a fresh confirmation, and produced the expected ticket after confirmation. A frustrated customer was offered a handoff. Accepting returned a reference that the operator could list and resolve. Both closes received model-generated summaries. The local Ollama check also resumed a saved file and exercised the offer and acceptance. [Hosted checks](hosted-features.json) · [Local checks](local-features.json)

## What was measured

- Both local release runs used commit `f2901fe` with Qwen3 8B, Whisper small and Kokoro. Each independently ran every fixture in all ten suites, including 13 text and two voice conversation scenarios. The local and hosted baseline used commit `b9c6d9e`, before resume and human review shipped. The second local release pass restarted after an interruption and saved each completed suite separately. Only the completed pass is counted. The suite definitions and datasets were identical across those revisions. A subsequent change to the wording of provider-limit messages has separate tests in English, Spanish and Portuguese. The memory suite tests earlier-case recognition and linking. The separate release checks above exercise field restoration and the review queue.
- The hosted worker used the production Groq configuration, with `qwen/qwen3.8-27b` and fallback `openai/gpt-oss-20b`. Both models share their respective quotas with the public demo. Six suites logged rate limits, with repeated entries possible for a single customer turn. The hosted results measure behavior under that load. An unthrottled hosted comparison remains open. [Rate-limit entries by suite](hosted-quota-counts.json)
- All eight speech clips and twelve prerecorded local Kokoro read-backs were replayed against hosted Whisper after two clip files were missing from the first worker. The table uses the complete replay. Hosted conversations and latency used text. End-to-end hosted browser voice latency was unmeasured.
- A separate replay through the public website met expectations in eight of nine started cases. The tenth start hit the website's per-IP daily cap, so the remaining cases were left unrun there. This is separate from Groq's upstream limits. [Public replay outcomes](public-web.json)
- Each linked report has a JSON file beside it. Local failures with a saved conversation link to their synthetic records. The hosted report retains case-level failures. All evaluation inputs were synthetic.

To reproduce the two local passes with the local models installed, use a separate output directory for each pass so the second report cannot overwrite the first.

```sh
for pass in 1 2; do
  INTAKE_USE_FAKES=false INTAKE_LLM_KEEP_ALIVE=30m uv run python -m intake_agent.evals \
    --runs 1 --out "/tmp/nimbus-eval/release-$pass"
done
```

To repeat the hosted text suites directly, configure a benchmark Groq key as `INTAKE_LLM_API_KEY` in the environment. This bypasses the website's per-IP start counter and still uses the provider's quota.

```sh
INTAKE_USE_FAKES=false INTAKE_LLM_PROVIDER=openai_compatible \
INTAKE_LLM_MODEL=qwen/qwen3.8-27b INTAKE_SUMMARY_MODEL=qwen/qwen3.8-27b \
INTAKE_LLM_FALLBACK_MODEL=openai/gpt-oss-20b \
uv run python -m intake_agent.evals --no-voice --runs 1 \
  --suite extraction conversation summary safety knowledge multiturn memory \
  --out /tmp/nimbus-eval/hosted-text
```
