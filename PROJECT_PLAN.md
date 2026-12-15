# ConstructionLaw AI implementation plan

Build an evidence-backed construction law research assistant for central Indian regulations, Tamil Nadu and selected Chennai planning procedures.

## Current progress

The local pilot works end to end for original-edition source lookup and the synthetic agent failure demo. Of the ten topics below, **3 are complete for the local pilot, 6 are partially complete, and 1 is pending**.

- **Corpus** — 3 official PDFs indexed into 498 passages. Four scanned pages were flagged for review.
- **Retrieval evaluation** — Five configurations compared on 10 development questions. Adding the cross-encoder to hybrid search improved Recall@5 from **0.80 to 0.90** and NDCG@5 from **0.726 to 0.863**.
- **Agent failure demo** — A one-time failure triggered a retry of only the affected worker. A persistent failure returned a partial report with supported findings and a visible gap.
- **Verification** — All 12 tests passed in a fresh environment. The Streamlit retrieval playground and fault lab were exercised through the API.

## Topics and status

| Topic | Status | Implemented | Remaining topics |
| --- | --- | --- | --- |
| Project foundation | Complete | Python 3.11, locked dependencies, local Qdrant, key-free fixtures and test setup | — |
| Legal corpus and source review | Partial | Source register, official links and checksums for the original Tamil Nadu building rules, the central RERA Act and one Tamil Nadu RERA amendment | Provision-level amendment tracking, effective dates, Chennai procedures, and reviewed fire, labour, environmental and accessibility sources |
| PDF ingestion and citations | Partial | Digital extraction, OCR diagnostics, legal-aware chunking, immutable snapshots and links to exact PDF pages | Reviewed OCR text, structured tables and broader extraction validation |
| Vector retrieval and reranking | Complete | Local BGE embeddings, Qdrant, BM25+, jurisdiction and date filters, reciprocal rank fusion, cross-encoder reranking and clause lookup | — |
| Retrieval evaluation | Partial | Precision@K, Recall@K, MRR, NDCG and five retrieval configurations compared on development data | Larger reviewed dataset, held-out evaluation, chunking and embedding comparisons, and review of paraphrase misses |
| Multi-agent LangGraph workflow | Partial | Planner, building worker, legal worker, safety worker, synthesis and judge. Parallel execution, structured evidence and persisted checkpoints verified with fixtures | Live Gemini validation, reviewed project assessments, and human clarification and resume |
| Agent failure showcase | Complete | Streamlit fault lab with a one-time timeout, a one-time unsupported claim and a persistent unsupported claim. Targeted retries, partial answers and abstention verified | — |
| API, interface and observability | Partial | FastAPI, five Streamlit pages, saved run history, completed execution timelines and citation previews | Asynchronous jobs, live progress streaming, document review controls and optional LangSmith tracing |
| Agent and answer evaluation | Pending | — | Compare single-agent and multi-agent configurations. Measure faithfulness, citation accuracy, task coverage, failure recovery, latency and cost |
| Packaging and demo | Partial | Docker Compose for Qdrant, local setup and demo commands, and a GitHub Actions workflow | Full-stack containers, backup and restore verification, and a recorded walkthrough |

## Later enhancements

- Tamil and Hindi retrieval.
- Additional states and cross-jurisdiction comparisons.
- Automated regulatory change tracking.

See the [README](README.md) for setup and demo commands, the [pilot source register](data/manifests/pilot.json) for indexed editions, and the [development questions](data/evaluation/dev.jsonl) for the retrieval sample.
