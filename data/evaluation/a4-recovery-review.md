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

## Manual answer scores

All 20 cases were reviewed against their saved citation excerpts and the pinned benchmark rubric. Each final finding was scored for support, relevance and citation accuracy. A finding can describe a real rule but fail relevance when the question asks about a different instrument or procedure. Citation accuracy accounts for wrong provision labels even when the linked page contains supporting text. Coverage credits each required finding when its substantive parts are supported, including across multiple findings in one report.

| Metric | A4 |
| --- | ---: |
| Final findings supported | 36/48 |
| Final findings relevant | 22/48 |
| Final findings correctly cited | 26/48 |
| Final findings passing all three checks | 16/48 |
| Required findings covered | 14/21 |
| Expected abstentions observed | 5/5 |
| Abstentions explaining the expected gap | 0/5 |

| Case | Supported | Relevant | Correctly cited | Required coverage | Review note |
| --- | ---: | ---: | ---: | ---: | --- |
| AN-01 | 2/2 | 1/2 | 2/2 | 1/1 | The building-rule answer survives alongside a separate Planning Act duration. |
| AN-02 | 5/10 | 1/10 | 5/10 | 1/1 | Rule 24 answers the question. Several RERA findings incorrectly infer a written-agreement obligation for appointed building professionals. |
| AN-03 | 1/1 | 1/1 | 1/1 | 1/1 | The finding preserves location, measurement and height limit. |
| AN-04 | 2/3 | 1/3 | 2/3 | 1/1 | The first-pass building finding identifies Annexure XXII. Retries add unrelated RERA material. |
| AN-05 | 4/5 | 1/5 | 0/5 | 1/2 | The report gives the percentage and the certifiers but omits the scheduled-bank requirement. It also mislabels the supporting state form. |
| AN-06 | 2/2 | 2/2 | 2/2 | 1/1 | Both findings describe the same advance-payment limit. |
| AN-07 | 1/2 | 0/2 | 0/2 | 0/2 | The finding attributes the central repair rule to a Tamil Nadu Act. The other finding cites a model agreement with a different trigger. |
| AN-08 | 1/1 | 1/1 | 1/1 | 2/2 | Both approvals are covered. The reported gaps introduce Indiana and Tennessee. |
| AN-09 | 1/1 | 1/1 | 0/1 | 1/1 | Rule 14 supports Form I. The copy of Form I is mislabeled Rule 40. |
| AN-10 | 1/1 | 1/1 | 1/1 | 1/1 | Form E and the ordinary lead time are covered. |
| AN-11 | 7/8 | 3/8 | 4/8 | 2/2 | Section 31 and Form M answer the question. The report mislabels Form M and includes unrelated building-permit procedures. |
| AN-12 | 0/1 | 0/1 | 0/1 | 0/2 | The answer cites a state model agreement and omits both the requested central provision and the state rate formula. |
| AN-13 | 1/1 | 1/1 | 1/1 | 1/1 | The finding answers the question. Final review failed on invalid conflict IDs. |
| AN-14 | 8/9 | 8/9 | 7/9 | 1/1 | The first attempt gives the stop-work power. The retry supplies related procedural detail. |
| AN-15 | 0/1 | 0/1 | 0/1 | 0/2 | The retry presents central RERA's appeal deadline as a Planning Act rule. |
| AN-16–AN-20 | — | — | — | — | All five abstain with the same generic source message. Each omits its case-specific evidence gap. |

Eight retry findings reached final reports. Four passed all three manual checks, all in AN-14. The retry restored one supported procedural finding that the first judge response had omitted. The required stop-work finding was already present. No natural retry added a required finding. In AN-15, the planner dispatched only the legal worker. Both attempts retrieved RERA passages and the second retrieved central Section 44. The judge accepted the resulting wrong-Act attribution. Final review flagged the unanswered appeal question but left the incorrect finding visible.

All 15 answerable cases produced partial reports, including ones that supplied every required finding. AN-04 and AN-05 illustrate false gaps that repeat information already in the report. The passing retry findings in AN-14 and the wrong-law acceptance in AN-15 show why clearing a task gap alone is insufficient as a recovery metric.

Per-finding labels and notes are in `results/answer-eval/a4-ollama-natural-complete-20261216-163345/reviewed.jsonl`. Aggregate scores are in `manual-scores.json` in the same directory. The saved A1–A3 manual review uses a different model and provider, so score differences across those runs cannot isolate the effect of retries.

## Post-fix Ollama rerun

All 20 cases completed in one A4 run on snapshot `3873dbc2b41610edd01fd007`. The model digest, dataset, encoder, reranker and eligible editions match the original A4 run. The newer snapshot and workflow both changed. This comparison measures their combined effect. Neither run used injected timeouts.

| Metric | Original A4 | Post-fix A4 |
| --- | ---: | ---: |
| Required evidence groups cited | 14/17 | 15/17 |
| Reports marked complete | 0 | 11 |
| Partial reports | 15 | 3 |
| Expected abstentions observed | 5/5 | 5/5 |
| Unexpected abstentions | 0 | 1 |
| Technical errors | 0 | 0 |
| Total model calls | 85 | 82 |
| Median model-path time | 96.3 s | 83.7 s |
| Retried tasks whose gaps cleared | 2/6 | 5/8 |
| Extra retry calls | 18 | 18 |
| First-attempt accepted findings retained in retry cases | 14/14 | 7/8 |

AN-12 gained both evidence groups and AN-15 cited the expected Section 79 passage. AN-10 abstained after both workers exhausted retries, and AN-14 was marked complete with a citation to Section 125 while the expected Section 57 passage was absent. AN-06 still contained a contradictory payment-limit statement alongside the correct answer. AN-04 lost one previously accepted finding during final conflict review. Each expected abstention gave a case-specific explanation.

The old run crossed a Docker restart. Treat latency figures as descriptive. Report status and citation coverage are automatic measures. The post-fix run still awaits full manual grading. Outputs are in `results/answer-eval/a4-ollama-after-routing-fixes/`.

## Matched local run

The saved matched local A3 run, `results/answer-eval/a3-rerun`, used 69 calls across 20 cases. A4 used 16 more calls in total. That independent-run difference includes planner, worker and final-review variation. The event-derived retry cost is 18 calls. The artifact `results/answer-eval/a4-ollama-natural-complete-20261216-163345/comparison-vs-a3.json` records the paired metrics.

Docker became unresponsive during the original AN-11 attempt. The complete run combines AN-01 through AN-10 from the original segment and AN-11 through AN-20 after restarting the local services. The unfinished attempt and its calls are excluded from the totals. These runs have different timings and are unsuitable for a clean latency comparison.

## Controlled timeout

| Scenario | Injected tasks recovered in A4 | A3 calls | A4 calls | A4 first-attempt findings retained |
| --- | ---: | ---: | ---: | ---: |
| Live AN-08, legal worker | 1/1 | 4 | 6 | 5/5 |
| Offline three-worker fixture, legal worker | 1/1 | 5 | 7 | 2/2 |

Both controls inject a timeout before the first legal-worker retrieval. A3 left the task unresolved in both controls. In live AN-08, the retry recovered both required majority-transfer approvals from Section 15(1). The final answer was still partial and included first-attempt building findings that go beyond the question. The retention metric measures whether accepted text and citations survive in the final report, including findings a manual reviewer would grade as out of scope.

Live control artifacts are under `results/answer-eval/a3-ollama-injected-an08-20261216-163609` and `results/answer-eval/a4-ollama-injected-an08-20261216-163609`. The synthetic control is recorded in `results/answer-eval/a4-fixture-timeout-verification.json`.
