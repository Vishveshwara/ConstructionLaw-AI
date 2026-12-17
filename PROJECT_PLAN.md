# ConstructionLaw AI implementation plan

Focus on Tamil Nadu construction law and Chennai planning procedures. Keep the existing central legislation available for questions involving both the Act and Tamil Nadu rules.

## Current status

As of 17 December 2026, the local pilot supports source lookup, PDF uploads, saved reports, selected provision histories, model selection, date-scoped project assessment, a synthetic failure demo and A1–A4 answer evaluation. Project assessment still depends on verified source coverage.

## Implementation priorities

### P0 · Finish the source-lookup app

Ship a local pilot for named-edition research. A user can select an indexed edition or upload a PDF, choose a model, ask a question, open cited PDF pages, and revisit a saved report by heading.

- [x] Add the report generation and source search flow, visible loading state, and saved-report lookup to Streamlit. Show partial and abstained reports with their recorded gaps.
- [x] Verify source lookup and reopening in a new Streamlit session with local Qwen and the official snapshot. The Section 13(1) smoke test opened the correct PDF page. It returned a partial report because final review repeated the already answered question as a gap.
- [x] Run a live Chromium walkthrough against the official snapshot. Verified a named-edition answer and its PDF page link, blank-question validation, an unavailable-edition abstention, and reopening after a browser refresh.
- [x] Package the local pilot with a single launcher for FastAPI and Streamlit. Verified a Qdrant and SQLite backup restored into a separate instance by generating an answer and reopening a report from before the backup. [Startup and backup instructions](README.md#start-the-local-app)
- [x] Add direct PDF upload, local indexing and page links for stored files. Use local Ollama by default and require explicit selection before sending excerpts to a hosted model.
- [x] List saved reports by heading and retain duration and model selection for new runs. Allow per-report selection of Ollama, OpenRouter and Groq when configured.
- [x] Add editable suggested questions, an in-app guide and a benchmark explorer with review filters, recovery costs and retrieval metrics.
- [x] Prepare a [Streamlit Community Cloud package](README.md#host-on-streamlit-community-cloud) with visitor-supplied OpenRouter, Groq or Ollama Cloud keys, session-scoped uploads and reports, and keyword and provision search.
- [x] Keep Ollama visible when offline, refresh installed local models and add separate local and cloud setup tabs.
- [ ] Deploy the private package and verify a live report with a visitor key. Keep the saved local benchmark separate from future hosted evaluations.

Use the existing official corpus, 20 answer cases and 34 retrieval cases for pilot verification. Broader project assessment depends on reviewed source applicability. Reserve a fresh answer set for evaluation after the app workflow is ready.

### P1 · Evaluate and improve answers

- The workflow now reviews each finding for evidence support and relevance. Citation IDs must belong to retrieved, eligible passages. The graph excludes irrelevant findings, retries unresolved claims within the worker's existing attempt budget, and retains accepted findings from earlier attempts. Missing decisions leave the affected findings unapproved. Malformed, timed-out or misaddressed reviews produce no approvals for that review. Regression tests cover mixed findings, incorrect quantities, missing citations, citation scope errors and judge failures.
- A separate report review checks accepted findings together for contradictions, unanswered parts and missing facts. The graph withholds both sides of a flagged conflict and preserves unrelated findings. Coverage gaps or an unavailable report review produce a partial report when findings remain. In a controlled test, Qwen identified the contradiction and the unanswered fee question, and also flagged an exception the question never asked about. The answer benchmark should measure both missed gaps and false positives.
- The [20-case answer benchmark](data/evaluation/answers.jsonl) covers single-source and compound questions plus five assessment cases with expected gaps. The [saved A1–A3 review](data/evaluation/openrouter-answer-review.md) scores semantic support, relevance, citation accuracy and completeness. A3 retained all required findings covered by A2 and removed unrelated RERA material in two Planning Act cases. The [A4 recovery review](data/evaluation/a4-recovery-review.md) records targeted retry outcomes, model-call cost and preservation of accepted findings. The [runner](README.md#run-the-a4-recovery-comparison) supports a separately enabled timeout scenario.
- The [original A4 manual review](data/evaluation/a4-recovery-review.md#manual-answer-scores) found 14 of 21 required findings across 20 cases. Natural retries cleared two task gaps but added no required finding. In AN-15, the planner dispatched only the legal worker and the judge accepted a central RERA appeal rule as Planning Act evidence.

| Configuration | Planner and workers | Judge | Retry |
| --- | --- | --- | --- |
| A1 · Single-agent RAG | One retrieval and generation workflow | Off | Off |
| A2 · Multi-agent | Planner, workers and synthesis | Off | Off |
| A3 · Multi-agent with judge | Planner, workers and synthesis | On | Off |
| A4 · Multi-agent with recovery | Planner, workers and synthesis | On | On |

#### Answer quality fixes · 17 December

The suite passed 121 tests. Targeted local Qwen replays covered the central defect rule in AN-07, both the complaint provision and state form in AN-11, the late possession and interest provisions in AN-12, and both required appeal findings in AN-15. The five assessment cases produced specific evidence gaps without model calls. These checks span iterations of the workflow and index. The original benchmark remains the baseline.

- [x] Route named instruments to eligible editions, carry edition limits through retries and supply source metadata to workers and the judge. Reject identifiable instrument and provision mismatches before model review.
- [x] Separate central and state research tasks, including tasks sharing the same worker. Keep explicit references in retrieval and promote a related provision that cites the requested section.
- [x] Separate lettered Gazette forms and the model agreement at ingestion. Exclude marginal captions from the body of the pinned central Gazette. Snapshot `3873dbc2b41610edd01fd007` contains all 34 editions, including all 92 central Act section labels.
- [x] Reopen AN-11 and AN-12 through the local API on that snapshot. Both returned two verified quotations and no outstanding gaps. AN-11 cited Section 31 and Rule 37 in 132.66 seconds including model loading. AN-12 cited Section 18 and Rule 18 in 53.05 seconds. Earlier attempts remain in saved reports. The interrupted Docker run is excluded.
- [x] Map requested parts to accepted claim IDs in final review. Distinguish technical failures from unsupported answers. Explain common assessment gaps without using unapproved source text.
- [x] Rerun all 20 A4 cases with local Ollama on snapshot `3873dbc2b41610edd01fd007`. Recorded 15/17 evidence groups, 11 complete reports, 3 partial reports, 5 expected abstentions and 1 unexpected abstention. [Benchmark results](data/evaluation/a4-recovery-review.md#post-fix-ollama-rerun)
- [ ] Regrade all 20 cases after the changes. Count false report gaps, missed qualifiers and extra unrelated claims. Repeat the matched A1–A4 comparison on one snapshot and model before attributing quality or cost changes to retries.

#### Evaluation targets

- Measure claim faithfulness, claim-to-citation accuracy, answer relevance, completeness, planner coverage, abstention, failure detection and recovery, and false acceptance and rejection. Report median and P95 latency, tokens and measurable RAM and VRAM use. Use manually verified legal evidence as ground truth. Expand the dataset after the comparison is reproducible.
- Proposed initial targets are **100% citation validity**, **95% claim faithfulness**, **90% answer completeness**, **95% injected failure detection** and **90% recovery of recoverable failures**. These are targets for the answer benchmark. The current measurements cover retrieval, version lookups and source eligibility.

### Retrieval diagnosis and task decomposition

- `HO-12` requires evidence from the central RERA Act and the Tamil Nadu rules. In the saved run, the central passage ranked 2nd in BM25+, 8th after fusion and 14th after reranking. The state passage was absent from both top-30 candidate lists. Check source eligibility and gold page text, then compare one combined query with two evidence requests and measure coverage for each part.
- `TN-02` missed the Rule 4 passage in both top-30 candidate lists. Inspect the extracted passage and its search text before comparing heading enrichment, query rewriting, parent-child retrieval or alternative embeddings. Keep the original citation text intact.
- The graph already uses LangGraph `Send` and dispatches at most one task per worker type. Test multiple independent subtasks for the same worker with separate IDs and retry budgets. Bound local concurrency to the model host's capacity.
- Use any case that drives a retrieval change as a regression case. Build a fresh final evaluation set before reporting tuned retrieval performance. Keep the saved 34-case run as the baseline for its snapshot and settings.

### P2 · Live recovery and legal coverage

- Keep the deterministic fault lab for CI. Add a separately enabled Qwen demo using real retrieval and eligible public editions. Demonstrate multi-worker execution, isolated retry, a partial report and abstention. Exercise worker timeout, empty retrieval, unsupported and out-of-scope claims, wrong-jurisdiction evidence, malformed output, judge timeout, persistent failure and Ollama unavailability.
- Review applicability for a defined set of Tamil Nadu and Chennai questions. Verify amendment and commencement chains, current CMDA inspector delegation and completion-certificate procedures. Add official fire, labour, environmental and accessibility sources for the safety worker, with edition-level review and model permissions.

### P3 · Live execution and final demo

- Stream real LangGraph events to Streamlit through FastAPI SSE. Show worker start and finish, retrieved evidence, rejection reasons, retry attempts and final status. Record latency and token usage where the provider exposes it. Keep SQLite history consistent with streamed events. Keep LangSmith optional.
- Publish reproducible benchmark commands and outputs, and record the end-to-end demo.

## Implemented scope and verification

### Project foundation · Complete

- Python 3.11, locked dependencies, local Qdrant, synthetic fixtures and a pytest suite.

### Legal corpus and source review · Partial

- Snapshot `c6f3e37d40248555a35f1e83` contains **34 official PDF editions and 1,963 passages**. It includes the central RERA Act, Tamil Nadu RERA Rules, Tamil Nadu building rules and selected Gazettes, the Planning Act with its 2025 and 2026 amendments and commencement notices, and Chennai planning procedures. The manifest includes 13 named reference editions, including the older CMDA volume, BRAP 2019, CMDA Online PPA, the Greater Chennai Corporation SOP and the Model Building Bye-Laws. [Pilot source register](data/manifests/pilot.json)
- Date-based lookup covers **10 provisions** through 15 December 2026. These are Tamil Nadu RERA Rule 36(1), building Rules 2(58), 2(105-B), 2(105-D), 9(2), 20(1), 39(25) and 47(8), and Planning Act Sections 47-A(2) and 49(1). Version selection checks the Gazette dates and the indexed source pages. [Provision history register](data/manifests/provisions.json)
- All 34 editions await applicability review for project assessments. The official corpus currently has 31 building-domain editions and three legal-domain editions. The safety worker has synthetic evidence in the fault lab.

### PDF ingestion and citations · Partial

- Checksum-pinned downloads, digital text extraction, legal-aware chunking, Gazette page ranges and direct links to the original PDF pages. Snapshot refreshes can reuse compatible passages and vectors before publishing the new index.
- Ten pages produced OCR text awaiting review and two pages had no usable text. Structured table extraction and broader extraction checks are pending.

### Vector retrieval and reranking · Complete

- Local BGE vector embeddings in Qdrant, BM25+ keyword retrieval, reciprocal rank fusion, BGE cross-encoder reranking and direct clause lookup. Search scopes can restrict jurisdiction, edition, authority area and domain. Project assessment also checks review status and effective dates.

### Retrieval evaluation · Partial

| Dataset | Cases | Recall@5, fusion → reranked | NDCG@5, fusion → reranked |
| --- | --- | --- | --- |
| [Development](data/evaluation/dev.jsonl) | 18 edition-scoped questions | 0.889 → 0.944 | 0.827 → 0.896 |
| [Held-out](data/evaluation/held_out.jsonl) | 16 cross-document questions | 0.750 → 0.938 | 0.691 → 0.839 |

- The held-out dataset has 34 cases in total. Reranking found all required pages for 15 of 16 cross-document questions and all four named-source questions. All nine version and date checks passed, and the source guard blocked all five unsupported assessments. The evaluator runs locally without a Gemini key.
- The metrics above match the stored artifacts and dataset hashes for the current snapshot. Chunking and embedding comparisons remain pending.

### Multi-agent LangGraph workflow · Partial

- An LLM planner, three specialised workers and an LLM judge run through LangGraph. The synthesis step collects current worker outputs by task and attempt. Each judge decision refers to a generated claim ID, which appears in the persisted execution timeline. SQLite persists the report and execution history.
- Docker-hosted Ollama runs the same structured steps with the installed Qwen `qwen3.5:9b-q4_K_M`. A live API run returned a finding citing the original RERA Gazette on PDF page 14 and saved the report. The workspace currently enables four editions for local generation through its per-edition configuration.
- OpenRouter and Groq are wired into the CLI, API and answer benchmark. Their responses pass through the existing agent schemas, and their source allowlist is separate from Ollama's. Tests cover request formatting, malformed output and provider errors. Live calls require a configured provider key. [Provider setup](README.md#run-with-openrouter-or-groq)
- Human clarification and run resume are pending. The answer benchmark still needs to measure how often model judgments correctly separate supported, irrelevant and unsupported claims.

### Synthetic agent failure showcase · Complete

- The Streamlit fault lab covers a one-time worker timeout, a transient unsupported claim and a persistent unsupported claim. The synthetic runs verify targeted retries, preservation of supported findings and a partial report or abstention when evidence remains insufficient.

### API, interface and observability · Partial

- FastAPI serves the source catalogue, retrieval, evidence citations, provision history and saved agent runs. Streamlit exposes those functions alongside the evaluation results and fault lab. Agent reports show completed execution timelines and cited PDF pages.
- The CLI prints graph updates during execution. Streamlit shows a loading indicator, displays the completed report and timeline, and can reopen saved reports by heading. Asynchronous jobs, live event streaming and document review controls are pending.

### Agent and answer evaluation · Partial

- Live Qwen verification covers a saved single-source API run with a claim verdict and a controlled review of three candidate findings. Cold model loading exceeded the request timeout on this host, and the API run completed after warming. The A1 runner performs one retrieval and at most one answer-generation call per question. Its dataset reuses cases from the retrieval benchmark, so the controlled A1–A4 comparison, semantic grading and a fresh final test set remain separate milestones. [Run the baseline](README.md#evaluate-the-single-agent-answer-baseline)
- The first local A1 run completed all 20 cases with 15 model calls. It cited 15 of 17 required evidence groups and abstained on all five expected assessment gaps. `AN-12` missed both required pages, and the `AN-06` spot review found a misstated rule despite a citation to the expected page. These counts cover citation pages and abstention. Full semantic scoring remains pending.
- The matched A2 run recorded all 20 cases. A2 cited 9 of 17 required evidence groups, attempted 30 model calls, and abstained on all five expected assessment gaps. Ollama timeouts and startup errors left six cases without answers. On the nine cases A2 answered, both configurations cited all nine required evidence groups. Treat the full-run difference as an observed reliability result and repeat the comparison with a stable model server before drawing answer-quality conclusions.
- The A2 rerun completed with no execution errors. It cited 14 of 17 evidence groups and made 38 model calls. A3 now runs both review stages with worker retries disabled and records their model calls. [A3 benchmark command](README.md#run-the-a3-judged-comparison)
- The matched A3 run recorded all 20 cases. Six partial reports cited six of the 17 required evidence groups. Five cases matched their expected abstentions. Eight cases ended with Ollama request timeouts, and one exceeded the graph deadline during claim review. The run attempted 41 model calls. A spot check found that the judge removed three findings from `AN-06` but kept an overbroad statement. A stable run and manual scoring are still needed for an answer-quality comparison.

### Packaging and demo · Partial

- Docker Compose runs Qdrant. The local launcher starts FastAPI and Streamlit, and the backup command preserves the active corpus and saved reports. The recorded demo and full-stack container packaging remain pending. GitHub Actions runs the pytest suite.

## Later enhancements

- Tamil and Hindi retrieval.
- Additional states and cross-jurisdiction comparisons.
- Automated regulatory change tracking.

See the [README](README.md) for setup, benchmark and demo commands and [SKILLS.md](SKILLS.md) for engineering guidance.
