# Multilingual intake, policy answers and human review

These synthetic text replays used the local Qwen3 8B model, with one run per case. The extraction, knowledge, multi-turn and handoff replays used commit `c6e2790`. The final summary replay used `753e638`, which also restores an omitted ticket reference. The earlier summary replay covered 46 of 47 expected facts and exposed that missing reference.

## Results

- All 67 extraction messages matched their expected fields, including 16/16 in Spanish and 16/16 in Portuguese. Both [previous local runs](../2026-12-07-repeat/README.md) scored 64/67.
- All eight multi-turn scripts passed. The agent applied 11/11 corrections and kept all 35 final field values, including the Portuguese broken-buckle category and the Spanish urgency correction.
- All nine policy conversations finished with the expected ticket. The agent cited the expected article in all seven answerable conversations and declined both unsupported questions. All nine answers passed the numeric grounding check.
- The final summaries retained every submitted ticket reference, with zero invented identifiers and zero fallbacks. The deterministic check found 46/47 expected facts and points. It missed a paraphrase in an abandoned ticket. The summary said the customer left “without describing the issue,” which the fixture scored using “description,” “what went wrong,” “what happened” or “problem.” [Summary report](2026-12-07-qwen3-8b-summary.md)
- All nine human-review scripts passed. Offers appeared on the expected turn in all three languages. Acceptances opened review, declines continued intake, and none of the neutral third-party reminders triggered an offer. [Scenario output](handoff.txt)
- The separate retrieval benchmark still missed relevant articles. Among 59 answerable questions, the expected article or articles appeared in the results for 51. The Spanish and Portuguese subsets scored 1/4 and 2/4 respectively.

[Extraction, knowledge and multi-turn report](2026-12-07-qwen3-8b-extraction-knowledge-multiturn.md) · [Machine-readable results](2026-12-07-qwen3-8b-extraction-knowledge-multiturn.json)

## Reproduce

With Ollama running locally, run the following from the repository root.

```sh
INTAKE_USE_FAKES=false uv run python -m intake_agent.evals --suite extraction knowledge multiturn summary --runs 1
INTAKE_USE_FAKES=false uv run python -m intake_agent.scenarios --spec evals/datasets/scenarios_indirect_handoff.json --channel text --runs 1
```

The [handoff cases](../../../evals/datasets/scenarios_indirect_handoff.json) verify the exact turn when an offer appears. They cover accepting after a second reminder, declining and continuing after a direct complaint, and mentioning repetition in a neutral context. Each script runs in English, Spanish and Portuguese.
