# ConstructionLaw AI

ConstructionLaw AI searches official Indian construction documents by meaning, keywords and provision numbers. The source lookup returns evidence from a named edition. A separate synthetic demo runs a planner, specialised workers, synthesis, judge and bounded recovery in LangGraph.

See the [implementation plan](PROJECT_PLAN.md) for subsequent milestones.

## Setup

Run these commands in PowerShell from the repository root. The project uses Python 3.11 and a locked environment. The fixture path works without a model API key or Docker.

```powershell
python -m pip install --user uv
python -m uv sync --python 3.11 --extra dev --extra ui
.\.venv\Scripts\python.exe -m pytest -q
```

## Run the agent failure demo

```powershell
$env:DATA_DIR = "data/processed/demo"
$env:APP_ENV = "demo"
$env:FAULT_LAB_ENABLED = "true"
.\.venv\Scripts\python.exe -m scripts.fixture
.\.venv\Scripts\python.exe -m scripts.research --fixture --fault unsupported_once --query "What permits, registration, and fire safety review are needed?"
```

The judge checks the injected safety claim against the actual fixture passage. The CLI shows rejection, scheduling and attempt 2. Planning and registration findings are retained. Use `--fault unsupported_persistent` to see a partial report after three safety attempts, or `--fault timeout_once` to exercise a worker execution failure. The fixture uses token-hash vectors and deterministic model responses.

To open the demo in the browser, start the API using the same fixture environment, then start Streamlit in another terminal.

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

Open the Fault Injection Lab and choose a scenario. The Research assistant, Document library and Retrieval playground use the same active snapshot. The Evaluation page reads benchmark artifacts in `results/`.

## Index and search official PDFs

Use a fresh PowerShell terminal for the official corpus. The source register includes the original Tamil Nadu building rules, a Tamil Nadu RERA amendment and the original Gazette edition of the central RERA Act. The three PDFs are checksum-pinned for local lookup. They remain pending applicability review.

```powershell
python -m uv sync --python 3.11 --extra dev --extra ui --extra models
docker compose up -d qdrant
$env:QDRANT_URL = "http://localhost:6333"
$env:DATA_DIR = "data/processed"
.\.venv\Scripts\python.exe -m scripts.fetch_sources
.\.venv\Scripts\python.exe -m scripts.ingest --manifest data/manifests/pilot.json
.\.venv\Scripts\python.exe -m scripts.search --edition tncdbr-2019-original --query "Which rule covers written permission for development?"
.\.venv\Scripts\python.exe -m scripts.search --edition tncdbr-2019-original --query "Where do I need formal approval before beginning construction?"
```

The citation for Rule 4 opens PDF page 14, printed Gazette page 12. Start the API again to load a newly published snapshot. For a single-process offline setup, Qdrant can also run embedded when `QDRANT_URL` is unset. Use a different `DATA_DIR` for each embedded corpus and stop the API before running an embedded ingestion or CLI search against its data directory.

Install English Tesseract language data and set `TESSDATA_PREFIX` to its directory if scanned-page diagnostics are needed. OCR pages are reported for review before their content can enter a snapshot.

### Evaluate retrieval

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --out results/pilot
```

This command compares BM25+, dense retrieval, fusion, dense reranking and hybrid reranking. It saves per-question rankings, stage timings and a JSON summary with the model and corpus identity. The ten development questions cover three provisions in the same original edition. Use the results to catch regressions in that lookup path. A broader reviewed and held-out benchmark is a separate milestone.

In the local three-source run, the indexes held 498 passages. Fusion scored 0.80 Recall@5 and 0.726 NDCG@5. Adding the cross-encoder yielded 0.90 Recall@5 and 0.863 NDCG@5.

- The broad authorization paraphrase missed Rule 4 before reranking. Improve candidate generation for that question family and test against new paraphrases.
- The question about planning permission outside the Chennai Metropolitan Area ranked Annexure XIX ahead of the relevant Rule 5. This case needs a ranking improvement.

The measured run is under `results/pilot-three-sources/` in the local workspace.

### Current coverage

- Original-edition lookup uses BGE embeddings, Qdrant, BM25+, reciprocal rank fusion and a BGE cross-encoder. BM25+ uses the same keyword retrieval pattern and preserves positive scores for matches in the small fixture corpus.
- Source review and effective dates currently apply at the document-version level. Provision-level amendment reconciliation, table extraction and a reviewed project-assessment corpus are pending. The pilot manifest returns no eligible passages for a current-law assessment.
- The Gemini adapter requires `GOOGLE_API_KEY`, `LLM_MODEL` and explicitly model-approved evidence. Synthetic fixtures exercise all six workflow stages without credentials. The checked-in official sources have external model use disabled pending review.
- The local app serves synchronous runs with persisted LangGraph history and a completed timeline. Asynchronous jobs, live event streaming to Streamlit, human clarification and offline agent benchmarking are later milestones.
