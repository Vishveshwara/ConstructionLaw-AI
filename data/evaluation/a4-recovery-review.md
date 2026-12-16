# A4 recovery benchmark

The original hosted model `meta/muse-ember-1.1:free` was unavailable during the planner replay. The live recovery benchmark uses the installed Ollama model `qwen3.5:9b-q4_K_M` at digest `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`, with the identical 20-case dataset, corpus snapshot `c6f3e37d40248555a35f1e83`, embedding model and reranker. Preliminary Groq attempts were stopped after repeated HTTP 429 responses and are outside the measurements.

## Natural failures

| Metric | A4 |
| --- | ---: |
| Cases completed | 20 |
| Failed first-attempt worker tasks retried | 6 |
| Retried tasks whose task gap cleared | 2/6 |
| Extra worker and claim-judge calls attributable to retries | 18 |
| First-attempt accepted findings retained in retry cases | 14/14 |
| Total model calls | 85 |

The two cleared tasks were in AN-14 and AN-15. In AN-14, the retry retained and expanded an already accepted answer under Section 57, with additional procedural detail. In AN-15, the retry misattributed central RERA's 60-day appeal rule to the Planning Act and missed the requested Section 79 answer. Both retries produced findings that survived final review. Only AN-14 produced a valid finding for the requested legal question, and its required finding was already present on the first attempt.

The saved matched local A3 run, `results/answer-eval/a3-rerun`, used 69 calls across 20 cases. A4 used 16 more calls in total. That independent-run difference includes planner, worker and final-review variation. The event-derived retry cost is 18 calls. The artifact `results/answer-eval/a4-ollama-natural-complete-20261216-163345/comparison-vs-a3.json` records the paired metrics.

Docker became unresponsive during the original AN-11 attempt. The complete run combines AN-01 through AN-10 from the original segment and AN-11 through AN-20 after restarting the local services. The unfinished attempt and its calls are excluded from the totals. These runs have different timings and are unsuitable for a clean latency comparison.

## Controlled timeout

| Scenario | Injected tasks recovered in A4 | A3 calls | A4 calls | A4 first-attempt findings retained |
| --- | ---: | ---: | ---: | ---: |
| Live AN-08, legal worker | 1/1 | 4 | 6 | 5/5 |
| Offline three-worker fixture, legal worker | 1/1 | 5 | 7 | 2/2 |

Both controls inject a timeout before the first legal-worker retrieval. A3 left the task unresolved in both controls. In live AN-08, the retry recovered both required majority-transfer approvals from Section 15(1). The final answer was still partial and included first-attempt building findings that go beyond the question. The retention metric measures whether accepted text and citations survive in the final report, including findings a manual reviewer would grade as out of scope.

Live control artifacts are under `results/answer-eval/a3-ollama-injected-an08-20261216-163609` and `results/answer-eval/a4-ollama-injected-an08-20261216-163609`. The synthetic control is recorded in `results/answer-eval/a4-fixture-timeout-verification.json`.
