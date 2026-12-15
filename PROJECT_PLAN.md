# ConstructionLaw AI implementation plan

Build an evidence-backed construction law research assistant for central Indian regulations, Tamil Nadu and selected Chennai planning procedures.

## Current status

As of 15 December 2026, **3 topics are complete for the local pilot, 6 are partial, and 1 is pending**. The local pilot supports original-edition lookup, selected provision histories, a synthetic failure demo, and live source lookup through Qwen. All **58 tests passed**.

### Project foundation · Complete

- Python 3.11, locked dependencies, local Qdrant, synthetic fixtures and a pytest suite.

### Legal corpus and source review · Partial

- Snapshot `c6f3e37d40248555a35f1e83` contains **34 official PDF editions and 1,963 passages**. It includes the central RERA Act, Tamil Nadu RERA Rules, Tamil Nadu building rules and selected Gazettes, the Planning Act with its 2025 and 2026 amendments and commencement notices, and Chennai planning procedures. The manifest includes 13 named reference editions, including the older CMDA volume, BRAP 2019, CMDA Online PPA, the Greater Chennai Corporation SOP and the Model Building Bye-Laws. [Pilot source register](data/manifests/pilot.json)
- Date-based lookup covers **10 provisions** through 15 December 2026. These are Tamil Nadu RERA Rule 36(1), building Rules 2(58), 2(105-B), 2(105-D), 9(2), 20(1), 39(25) and 47(8), and Planning Act Sections 47-A(2) and 49(1). Version selection checks the Gazette dates and the indexed source pages. [Provision history register](data/manifests/provisions.json)
- All 34 editions await applicability review for project assessments. Remaining source work covers later amendments, current CMDA inspector delegation and completion-certificate procedures, and reviewed fire, labour, environmental and accessibility sources.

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
- `HO-12` missed the required central RERA delayed-possession and state interest-formula pages. The development case `TN-02` still misses the Rule 4 authorization paraphrase. Chunking and embedding comparisons remain pending.

### Multi-agent LangGraph workflow · Partial

- Planner, building worker, legal worker, safety worker, synthesis and judge. Eligible source domains determine worker dispatch. Each worker receives at most one task per plan, and the judge receives the current findings with their cited passages. SQLite persists the report and execution history.
- Docker-hosted Ollama runs the same structured steps with the installed Qwen `qwen3.5:9b-q4_K_M`. A live API run returned a finding citing the original RERA Gazette on PDF page 14 and saved the report. The workspace currently enables four editions for local generation through its per-edition configuration. Gemini remains a separate provider option.
- Human clarification and resume are pending. The live smoke test showed the judge can accept findings beyond the question's scope, which remains an answer-evaluation case.

### Agent failure showcase · Complete

- The Streamlit fault lab covers a one-time worker timeout, a transient unsupported claim and a persistent unsupported claim. The synthetic runs verify targeted retries, preservation of supported findings and a partial report or abstention when evidence remains insufficient.

### API, interface and observability · Partial

- FastAPI serves the source catalogue, retrieval, evidence citations, provision history and saved agent runs. Streamlit exposes those functions alongside the evaluation results and fault lab. Agent reports show completed execution timelines and cited PDF pages.
- Asynchronous jobs, live progress in Streamlit, document review controls and optional LangSmith tracing are pending.

### Agent and answer evaluation · Pending

- Compare single-agent and multi-agent runs on the same live source questions using Qwen. Measure claim faithfulness, citation accuracy, coverage, failure recovery, latency and resource use. The current benchmark scores retrieved pages and source eligibility, and the live Qwen work covers a smoke test.

### Packaging and demo · Partial

- Docker Compose runs Qdrant, the README documents local setup and model configuration, and GitHub Actions runs the pytest suite. Full-stack containers, backup and restore verification, and a recorded walkthrough are pending.

## Later enhancements

- Tamil and Hindi retrieval.
- Additional states and cross-jurisdiction comparisons.
- Automated regulatory change tracking.

See the [README](README.md) for setup, benchmark and demo commands.
