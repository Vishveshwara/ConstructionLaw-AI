# Saved OpenRouter answer review

The review covers the 20 matched cases in the saved A1, A2 and A3 OpenRouter runs on snapshot `c6f3e37d40248555a35f1e83` and model `meta/muse-ember-1.1:free`. Each finding was checked against its saved excerpts. A finding fails relevance when it bundles material out-of-scope procedure, and citations fail when a displayed provision materially misidentifies the supporting text. Required findings are scored individually for supported coverage, including when a generated finding bundles a correct answer with unrelated material. The reviewed JSONL files and aggregate scores are in `results/answer-eval`.

| Metric | A1 | A2 | A3 |
| --- | ---: | ---: | ---: |
| Generated findings supported | 21/21 | 12/14 | 13/13 |
| Generated findings relevant | 19/21 | 9/14 | 10/13 |
| Generated findings correctly cited | 17/21 | 11/14 | 12/13 |
| Required findings covered | 19/21 | 16/21 | 17/21 |
| Expected abstentions observed | 5/5 | 5/5 | 5/5 |
| Abstentions explaining the expected evidence gap | 0/5 | 0/5 | 0/5 |
| Required evidence groups cited | 14/17 | 12/17 | 13/17 |

## Priority cases

- **AN-08**. All three configurations covered both written approvals under Section 15(1). A3's judge excluded the building finding about a change of registered developer. The worker retrieved original Tamil Nadu building Rule 25 on PDF pages 30–31. It requires notification and permission before the replacement developer resumes work when the change occurs during construction. That can be useful conditional context for a project handover. Both required majority-transfer approvals survived. The separate final review failed, leaving a partial report, and the planner speculated about US jurisdictions in the missing-facts field.
- **AN-11**. A2 and A3 stopped at planning. A1 identified central Section 31(1) and Form M. The form on PDF page 30 identifies Rule 37(1), but the citation interface displays Rule 40.
- **AN-12**. A2 and A3 stopped at planning. A1 cited a Tamil Nadu model agreement that describes monthly interest for delayed possession. It omitted the central Section 18(1) proviso and original Tamil Nadu Rule 18 formula requested in the question.

## Effect of judging

A3 covered every required finding covered by A2. Its one additional required finding came from AN-01, where A2 failed at planning. The A3 trace records three claim-level relevance exclusions and zero claim-level evidence rejections. In AN-14 and AN-15, the judge excluded central RERA material while keeping the requested Planning Act findings. AN-15's A2 answer misattributed the central RERA appeal regime to the supplied Planning Act compilation. The other A2 support failure, AN-05, blended state certification duties into the central answer. A3's worker drafted a central-only answer and the judge accepted it. A3 still passed through some supported but extraneous material, including Tamil Nadu agreement procedure in AN-06.

The saved runs used independent planner and worker calls. The older A3 traces preserve exclusion reasons and claim IDs, with no rejected draft text. They support case-level comparisons and identification of specific exclusions, while exact false-rejection rates would require the excluded drafts and their citations.

## Planner replay

Both saved AN-11 and AN-12 planner failures in A2 and A3 recorded the adapter's generic unfinished-response error. That path could be reached by a non-stop finish reason or empty content. The adapter handled schema validation through a different error path. The saved rows carry no provider finish reason, content length, usage or generation ID to distinguish those possibilities.

Three live replays per case with the original planner request, model slug and 4,096 output-token limit returned HTTP 404. OpenRouter reported that the free model was unavailable and pointed to the paid slug. None of the replay responses reached generation or schema validation. The historical stop reason remains unknown. The replay records are `results/answer-eval/openrouter-planner-reproduction.jsonl` and `results/answer-eval/openrouter-planner-reproduction-detail.jsonl`.

The adapter now reports token-limit termination with empty or partial content, a normal stop with empty content, invalid JSON and model schema validation as distinct errors. The planner prompt and output-token limit are unchanged. [OpenRouter response fields](https://learn.openrouter.ai/courses/first-request/read-the-response)
