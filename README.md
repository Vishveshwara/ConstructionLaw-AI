# ConstructionLaw AI

ConstructionLaw AI focuses on Tamil Nadu building rules, planning and RERA, including the central legislation already in the library. Select a suggested question, edit it, then choose **Search sources** for cited passages or **Generate report** for a reviewed answer. Open **How to use** in the sidebar for examples and guidance.

[Start locally](#start-the-local-app) · [Host on Streamlit Community Cloud](#host-on-streamlit-community-cloud) · [Read the benchmarks](#read-the-benchmarks)

See the [implementation plan](PROJECT_PLAN.md) for verified progress and priorities and [SKILLS.md](SKILLS.md) for engineering guidance.

## Setup

Run these commands in PowerShell from the repository root. The project uses Python 3.11 and a locked environment. The fixture path works without a model API key or Docker.

```powershell
python -m pip install --user uv
python -m uv sync --python 3.11 --extra dev --extra ui
.\.venv\Scripts\python.exe -m pytest -q
```

## Start the local app

Once you have indexed the [official sources](#index-and-search-official-pdfs), start Qdrant and launch the app from the repository root. Start Ollama separately if you use [local answer generation](#run-live-source-lookup-with-local-qwen).

```powershell
docker compose up -d qdrant
$env:QDRANT_URL = "http://127.0.0.1:6333"
.\.venv\Scripts\python.exe -m scripts.app
```

Open [ConstructionLaw AI](http://127.0.0.1:8501). The launcher waits for the API and runs both services on loopback. Press Ctrl+C in the launcher terminal to stop both. Use `--api-port` or `--ui-port` to run a separate local instance. Stopping the app preserves the processed catalogue and saved reports in `DATA_DIR` and the vectors in the Compose Qdrant volume.

Set `QDRANT_URL=http://127.0.0.1:6333` in `.env` to reuse the Compose index when launching from a new terminal. If the app warns that the dense collection is missing, verify that Qdrant is running and that the app uses the same Qdrant URL and `DATA_DIR` as ingestion.

### Upload a PDF and ask about it

Open **Document library**, choose a PDF up to 20 MiB, and select **Index PDF**. Choose the uploaded filename in **Research assistant** to search its passages or generate a report. The document becomes searchable as soon as indexing finishes. Identical files reuse the same entry. The parser uses the PDF text layer and reports skipped pages. Image-only PDFs need a reviewed OCR text layer to become searchable.

Uploaded documents are searched by explicit selection. Answer generation uses installed local Ollama models by default. To use OpenRouter or Groq with an upload, select the provider and explicitly allow it to receive retrieved excerpts from that PDF. Uploads stay separate from the official corpus for project assessment. Reports link to the stored PDF and the original page number. On a fresh installation, install the `models` extra before indexing.

### Choose a model and reopen reports

In **Research assistant**, choose **Provider** and **Model** for the report you are about to generate. Ollama shows installed local models. OpenRouter and Groq appear when their server-side keys are configured. Choose a listed model or enter its ID. The provider's account limits and model compatibility apply. [OpenRouter model catalog](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties) · [Groq model listing](https://console.groq.com/docs/api-reference#models-list)

**Saved reports** lists completed reports by a heading derived from the question. Select a heading to reopen the report. New reports show elapsed generation time, including retrieval and review, and the provider and model used. Earlier reports keep their existing findings and citations.

Search saved reports by part of the heading or the UTC date in YYYY-MM-DD format. A **Failed** report indicates a technical issue. An **Abstained** report has no answer the app could support. A **Partial** report keeps supported findings and lists unresolved issues. A **Complete** status means the workflow reported no remaining gaps. Check the linked pages before relying on a finding.

### Document selection and project assessment

For a question spanning multiple official documents, leave **All indexed editions** selected. The planner sees only eligible titles and IDs. It can research separate documents in the same domain. The pilot recognizes common names for the Planning Act, central RERA Act, Tamil Nadu RERA Rules and original building rules. An explicitly selected edition limits the search, including on retries. A source outside the selected scope cannot supply a missing part.

When the app splits a paired central RERA and Tamil Nadu rules question into two explicit clauses, each worker selects a quotation. Review checks that each quotation matches one retrieved passage after whitespace normalization. Other questions can still receive paraphrased findings. Open **Sources** to inspect the provision, page and surrounding text.

Choose **Assess a project as of a specific date** to check applicability in Tamil Nadu on that date. The default is source lookup. Project assessment requires verified effective dates and review coverage. The pilot can explain several common evidence gaps even when no source qualifies. These suggestions do not verify project facts. Uploaded PDFs are available for source lookup only.

After updating an existing installation, rerun the official ingestion command with `data/manifests/pilot.json` and restart the app. This separates Tamil Nadu Gazette forms and the model agreement from the last numbered rule and keeps the central Gazette's side headings out of the body text. Saved reports retain their original citations.

## Host on Streamlit Community Cloud

The hosted entry point runs the research workflow and BM25+ keyword and provision search in one process. The local app also supports vector search, reranking, persistent history and Ollama. The hosted version needs no separate FastAPI, Qdrant or Ollama server.

1. From an installation with the [official documents indexed](#index-and-search-official-pdfs), run the following commands to rebuild the package and preview it locally. If you already have the deployment ZIP, start at step 2.

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.prepare_hosted
   .\.venv\Scripts\python.exe -m streamlit run app/cloud.py --server.address 127.0.0.1 --server.port 8502
   ```

2. Extract `results/constructionlaw-streamlit.zip` into a new **private** GitHub repository. Commit and push the extracted files at the repository root. Include the hidden `.streamlit/config.toml`, `app/corpus.json.gz`, `app/requirements.txt`, `src/` and `data/`. The package contains indexed source text. Check redistribution permissions before sharing it or making an app public. The export filters the active index against the pilot manifest and excludes uploads, demo files, sources without indexing or excerpt permission, local databases, logs and credentials.
3. Sign in to [Streamlit Community Cloud](https://share.streamlit.io/) with GitHub and grant access to the private repository. Select **Create app** and **Yup, I have an app**. Pick the repository, its branch and `app/cloud.py` as the main file. Under **Advanced settings**, select Python 3.11 and leave secrets empty. Select **Deploy**. See the [deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) and [dependency file rules](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
4. Try the suggested Planning Act question and click **Search sources**. Check that Section 57 opens in the Tamil Nadu Town and Country Planning Act. In **Document library**, the Reports column identifies the four official editions enabled for model access. Other editions remain searchable.
5. To test a report, choose OpenRouter, Groq or Ollama Cloud in the sidebar, enter your own key, select **Load models** and choose a chat model. You can also enter its exact ID. A report may make several billable calls. Open **Sources** to verify the pages, then download the report from **Saved reports**.

Open **Ollama setup → Ollama Cloud** for instructions. Create an [Ollama API key](https://ollama.com/settings/keys) and use the model name shown in the cloud catalogue. The deployed app connects to [Ollama Cloud](https://docs.ollama.com/cloud) over HTTPS. It cannot reach a visitor's local server via localhost. Cloud models lack [schema-constrained output](https://docs.ollama.com/capabilities/structured-outputs), so the app requests JSON and validates each response. If validation fails, try a different model.

For an existing deployment, rebuild the ZIP and update the extracted files on the deployed branch. Keep `app/cloud.py` as the entry point.

Each visitor provides their own key. The Streamlit server handles the key and sends requests to the selected provider. The model receives the question and retrieved evidence. Uploaded PDF excerpts require explicit consent for that provider. The hosted app indexes text PDFs up to 20 MiB total per session. It parses them using temporary files and keeps the search index and reports in session memory. **Clear session** clears the visitor's key, reports and uploads. Reloading the page starts a new [Streamlit session](https://docs.streamlit.io/develop/api-reference/caching-and-state/st.session_state). Avoid uploading confidential material to a server or provider you do not trust.

## Read the benchmarks

Open **Benchmarks → Answers**. The hosted page displays a saved local 20-case Ollama run. The local page also lets you choose other runs. **Needs review** shows cases with missing evidence, incomplete answers or unexpected outcomes. Expand **Recovery and cost** to compare naturally occurring and injected failures, retry calls and findings retained. Coverage measures required document and page groups. Verify the cited text before judging accuracy.

**Retrieval** compares how often the top five passages covered the required evidence. Expand **How to read the scores** for metric definitions. The displayed results describe saved experiments. Changing a model in the app does not rerun the benchmark.

## Back up and restore a pilot

Back up the active corpus and saved reports from a local Qdrant server. Use a new backup directory for each run. The backup contains report history, so store it with the same access controls as your app data.

```powershell
$env:QDRANT_URL = "http://127.0.0.1:6333"
.\.venv\Scripts\python.exe -m scripts.pilot_backup save results/pilot-backup
```

Restore to a separate Qdrant instance and a new data directory. The command restores the active collection, evidence catalogue, and saved reports, then checks the restored point count before publishing the local catalogue. [Qdrant collection snapshots](https://qdrant.tech/documentation/snapshots/)

```powershell
docker run -d --name constructionlaw-restored-qdrant -p 127.0.0.1:16333:6333 -v constructionlaw-restored-data:/qdrant/storage qdrant/qdrant:v1.18.0
$env:QDRANT_URL = "http://127.0.0.1:16333"
$env:DATA_DIR = "results/pilot-restored"
.\.venv\Scripts\python.exe -m scripts.pilot_backup restore results/pilot-backup
.\.venv\Scripts\python.exe -m scripts.app --api-port 18000 --ui-port 18501
```

Open the restored app at `http://127.0.0.1:18501`, search for a known provision, and reopen a saved report by heading. The backup includes indexed browser uploads. Keep your provider configuration and original official PDFs downloaded by the ingestion command separately.

## Run the agent failure demo

```powershell
$env:DATA_DIR = "data/processed/demo"
$env:APP_ENV = "demo"
$env:FAULT_LAB_ENABLED = "true"
.\.venv\Scripts\python.exe -m scripts.fixture
.\.venv\Scripts\python.exe -m scripts.research --fixture --fault unsupported_once --query "What permits, registration, and fire safety review are needed?"
```

The judge checks the injected safety claim against the actual fixture passage. The CLI shows rejection, scheduling and attempt 2. Planning and registration findings are retained. Use `--fault unsupported_persistent` to see a partial report after three safety attempts, or `--fault timeout_once` to exercise a worker execution failure. The fixture uses token-hash vectors and deterministic model responses.

The app's fault injection lab uses the synthetic snapshot. [Live recovery plans](PROJECT_PLAN.md#p2--live-recovery-and-legal-coverage)

To open the demo in the browser, start the API using the same fixture environment, then start Streamlit in another terminal.

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

Open the Fault Injection Lab and choose a scenario. The Research assistant, Document library and Retrieval playground use the same active snapshot. The Evaluation page reads benchmark artifacts in `results/`.

## Run live source lookup with local Qwen

Start Docker Desktop, run `docker compose up -d qdrant`, then start your existing Ollama container or native Ollama app. Check `http://127.0.0.1:11434/api/tags` for installed models. In **Research assistant**, choose **Ollama** and select **Refresh models** if the list is empty. **Ollama setup → Local Ollama** covers installation and testing. The host app uses Ollama's local chat API and validates the planner, worker and judge responses against the workflow schemas. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

With the official PDF snapshot running on Qdrant, use these settings in PowerShell or put the corresponding assignments in `.env`.

```powershell
$env:QDRANT_URL = "http://127.0.0.1:6333"
$env:LLM_PROVIDER = "ollama"
$env:LLM_MODEL = "qwen3.5:9b-q4_K_M"
$env:OLLAMA_URL = "http://127.0.0.1:11434"
$env:OLLAMA_SOURCE_EDITIONS = '["rera-2016-central"]'
.\.venv\Scripts\python.exe -m scripts.research --edition rera-2016-central --query "What does Section 13(1) of the original central RERA Act say about advances before a registered sale agreement?"
```

`OLLAMA_SOURCE_EDITIONS` is a JSON list of edition IDs allowed for local generation. Existing `allow_model` permissions still apply. Project assessments require source review and effective-date coverage.

To use the configured model in Streamlit, start the API and Streamlit with the commands above. In **Research assistant**, choose an edition, enter a question, and select **Generate report**. Expand **Sources** beneath a finding to open the cited PDF page. Use **Search sources** to look up passages directly when generation is unavailable.

## Run with OpenRouter or Groq

Set one provider and model at a time in your local `.env`. You can keep both keys in that file and switch using `LLM_PROVIDER` and `LLM_MODEL`. Use a fresh PowerShell terminal if you previously set those variables there. PowerShell environment variables take precedence over `.env`.

For OpenRouter, use the following settings. [OpenRouter API keys](https://openrouter.ai/settings/keys)

```dotenv
LLM_PROVIDER=openrouter
LLM_MODEL=nvidia/nemotron-3.5-super-vl:free
OPENROUTER_API_KEY=<your OpenRouter API key>
```

For Groq, use these settings. [Groq API keys](https://console.groq.com/keys)

```dotenv
LLM_PROVIDER=groq
LLM_MODEL=qwen/qwen3.8-27b
GROQ_API_KEY=<your Groq API key>
```

| Provider | Model ID for `LLM_MODEL` |
| --- | --- |
| OpenRouter | [`nvidia/nemotron-3.5-super-vl:free`](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free) |
| OpenRouter | [`google/gemma-4-31b-it:free`](https://openrouter.ai/google/gemma-4-31b-it:free) |
| OpenRouter | [`google/gemma-4-26b-a4b-it:free`](https://openrouter.ai/google/gemma-4-26b-a4b-it:free) |
| OpenRouter | [`z-ai/glm-5.3:free`](https://openrouter.ai/z-ai/glm-5.3:free) |
| OpenRouter | [`meta/muse-ember-1.1:free`](https://openrouter.ai/meta/muse-ember-1.1:free) (listed retirement date 16 December 2026) |
| Groq | [`qwen/qwen3.8-27b`](https://console.groq.com/docs/model/qwen/qwen3.8-27b) (preview) |

Hosted generation sends the research question and eligible excerpts to the chosen provider. Approve individual editions using `CLOUD_SOURCE_EDITIONS` or the manifest's `allow_model` setting. For example, to test source lookup with the original central RERA Act, add this assignment to `.env`.

```dotenv
CLOUD_SOURCE_EDITIONS=["rera-2016-central"]
```

With the official snapshot available, run one question from the repository root. Restart the API after switching providers or models to use the new settings in Streamlit.

```powershell
.\.venv\Scripts\python.exe -m scripts.research --edition rera-2016-central --query "What does Section 13(1) of the original central RERA Act say about advances before a registered sale agreement?"
```

The provider returns JSON for the planner, workers, and judges. The app validates each response against its schema. Provider errors and invalid responses appear in the run trace as agent failures. Free model availability and rate limits depend on the provider. [OpenRouter limits](https://openrouter.ai/docs/api/reference/limits) · [Groq limits](https://console.groq.com/docs/rate-limits)

## Index and search official PDFs

Use a fresh PowerShell terminal for the official corpus. The source register includes the original Tamil Nadu building rules, selected 2026 amendments, the central RERA Act, the original Tamil Nadu RERA Rules and the indexed Rule 36 amendment. The CMDA Second Master Plan volume and the Model Building Bye-Laws are available by selecting their editions. The PDFs are checksum-pinned for local lookup and remain pending applicability review.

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

### Source intake

The expanded local snapshot contains **1,963 passages from 34 PDF editions**. The refresh reuses passages and embeddings where the source metadata, model and chunking strategy match the active snapshot. Ten pages produced OCR text that awaits review, and two pages had no usable text.

- The uploaded 2017 Tamil Nadu RERA Gazette and CMDA development regulations matched their official files byte for byte. Choose edition `tn-rera-2017-original` for the original state rules or `cmda-second-master-plan-volume-ii-may-2013` for the older Chennai volume.
- The manifest links selected 2020–2026 Gazette amendments to the 2019 building rules. The notices are searchable by edition. See the provision history for changes with verified dates and page citations.
- The Model Building Bye-Laws use the official NITI for States copy so links match its PDF pagination. Choose `mbbl-2016-model` for these model provisions. The app displays source locators for this reference edition.
- The Planning Act intake includes the CMDA compilation and the 2025 and 2026 amendment publications with their commencement notices.

### Planning Act and Chennai inspection sources

| Source | How to use it |
| --- | --- |
| [Tamil Nadu Town and Country Planning Act, 1971](https://www.cmdachennai.gov.in/pdfs/tntcp_act.pdf) | Select `tn-town-country-planning-act-cmda` for the supplied CMDA compilation. Search section numbers directly, including Section 9-C and Section 49. Review later amendments alongside this edition. |
| [Act 38 of 2025](https://www.stationeryprinting.tn.gov.in/extraordinary/2025/263_Ex_IV_2_2025.pdf#page=31) and [Single Window Portal and commencement notification](https://www.stationeryprinting.tn.gov.in/extraordinary/2025/667_Ex_II_2_2025.pdf#page=1) | The Gazette appoints 28 October 2025 as the commencement date and identifies the [official Single Window Portal](https://onlineppa.tn.gov.in/SWP-web/login). The amendment edition indexes PDF pages 31–34. |
| [Act 14 of 2026](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/397_Ex_IV_2_2026.pdf#page=2) and [commencement notice](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/476_Ex_II_2_2026.pdf#page=1) | Search the distinct amendment and commencement editions. Only the relevant original PDF page of Gazette 397 is indexed. The commencement notice appoints 5 November 2026. |
| [Planning permission site inspection procedure](https://www.cmdachennai.gov.in/pdfs/BRAP/APU-Site-Inspection-Procedure.pdf) and [checklist](https://www.cmdachennai.gov.in/pdfs/BRAP/APU-Site-Inspection-Checklist.pdf) | Select a BRAP 2019 reference edition for inspection steps or the inspection form. Office Order 13/2019 records their publication. |
| [Progress and completion certificate inspection procedure](https://www.cmdachennai.gov.in/pdfs/BRAP/EC-CC-Inspection-Procedure.pdf) and [completion checklist](https://www.cmdachennai.gov.in/pdfs/BRAP/EC-CC-Inspection-Checklist.pdf) | Select the relevant BRAP reference edition for its inspection stages or checklist. The [completion norms](https://www.tnurbantree.tn.gov.in/wp-content/uploads/sites/110/2020/01/Com-Buldg-Deve-Rule-2019.pdf#page=213) are already in Annexure XXIII of the indexed 2019 rules. |
| [Risk classification table](https://www.cmdachennai.gov.in/pdfs/BRAP/APU-RiskBasedClassification.pdf) and [G.O. 86/2019](https://www.cmdachennai.gov.in/pdfs/BRAP/go86-2019.pdf) | Select these editions for the BRAP 2019 risk categories and inspection delegation. |
| [CMDA Online PPA site inspection SOP](https://www.cmdachennai.gov.in/pdfs/SOP-SiteInspection-PPA.pdf) | Select `cmda-online-ppa-site-inspection-sop` for scheduling, the inspection form, photographs and geotagging. |
| [CMDA Online PPA construction-stage SOP](https://www.cmdachennai.gov.in/pdfs/SOP-StagesofBuilding-PPA.pdf) | Select `cmda-online-ppa-construction-stage-sop` for the published commencement, plinth and last-storey intimation workflow. Its 12 m threshold reflects the original rule. |
| [CMDA Online PPA document checklist](https://www.cmdachennai.gov.in/pdfs/CheckListOnlinePPA.pdf) | Select `cmda-online-ppa-document-checklist` for the published high-rise and non-high-rise application upload checklist. |
| [Greater Chennai Corporation Town Planning SOP](https://chennaicorporation.gov.in/gcc/SOP/Town%20planning_SOP.pdf) | Select `gcc-town-planning-permit-sop` for the Corporation's planning permission and building permit workflow. Section 6.6 gives separate instructions for applicants who already hold CMDA planning permission. |

The CMDA-hosted copy of the 2019 building rules matches the 216 statutory pages already indexed. The Completion Certificate Norms PDF repeats six pages of that edition. The source register retains the existing citation pagination for both. The BRAP materials, CMDA Online PPA documents and Greater Chennai Corporation SOP are available as named reference editions. The current CMDA risk-based delegation and completion-certificate workflow on the Single Window Portal still require confirmation. [CMDA Online PPA source listing](https://cmdachennai.gov.in/onlineppa.html)

**Provision history** now includes Section 49(1)'s electronic filing wording and the before-and-after text summaries for the Section 47-A(2) proviso. Compare 4 and 5 November 2026 to see the change to the wetland-specific concurrence proviso in that subsection. Section 47-A(3) is outside that comparison. [2025 text](https://www.stationeryprinting.tn.gov.in/extraordinary/2025/263_Ex_IV_2_2025.pdf#page=33) · [2026 amendment](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/397_Ex_IV_2_2026.pdf#page=2)

### Look up a provision by date

Open **Provision history** in Streamlit and select an as-of date. The same lookup is available by CLI or at `GET /v1/provisions/tn-rera-rule-36-1?as_of=2026-11-06`.

```powershell
$env:QDRANT_URL = "http://localhost:6333"
.\.venv\Scripts\python.exe -m scripts.provision --id tn-rera-rule-36-1 --as-of 2026-11-05
.\.venv\Scripts\python.exe -m scripts.provision --id tn-rera-rule-36-1 --as-of 2026-11-06
```

The tracked table has four rows before 6 November 2026 and three from that date. The remaining rows and proviso are preserved. The timeline records the 2017 express commencement and uses the 2026 Gazette publication date as the basis for the deletion. The Gazette gives no separate commencement date. [Original Rule 36 table](https://stationeryprinting.tn.gov.in/extraordinary/2017/188_Ex_III_1a.pdf#page=13) · [Amending Gazette](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/481_Ex_III_1a_2026.pdf#page=1) · [Supreme Court discussion of publication](https://api.sci.gov.in/supremecourt/2020/1226/1226_2020_33_1501_24054_Judgement_23-Sep-2020.pdf#page=117)

The curated histories are in [provisions.json](data/manifests/provisions.json). Lookups check source editions and PDF pages against the active snapshot. If evidence or a date cannot be verified, or the request falls outside the recorded history, the app explains why it cannot select a version. Project assessments continue to use the separate corpus review rules.

### Tamil Nadu building-rule histories

The following building-rule provisions are available for as-of lookup. Dates use Gazette publication for the recorded changes, with the publication basis linked in the app. The surrounding rules and annexures remain available through source lookup.

| Gazette | Tracked provision | Earlier text covered |
| --- | --- | --- |
| [285](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/285_Ex_III_1a_2026.pdf) | Rule 39(25), Chennai high-rise approval route | [2023 substitution](https://www.stationeryprinting.tn.gov.in/extraordinary/2023/247_Ex_III_1a_2023.pdf), which is the start of this tracked history |
| [300](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/300_Ex_III_1a_2026.pdf) | Rule 47(8), public-purpose reservation in layouts | 2019 text and the [2020 change to transfer recipients](https://www.stationeryprinting.tn.gov.in/extraordinary/2020/41_Ex_III_1a.pdf#page=7) |
| [441](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/441_Ex_III_1a_2026.pdf) | Rule 2(105-D), definition of a third party | Begins with the October 2026 insertion |
| [460](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/460_Ex_III_1a_2026.pdf) | Rule 2(58), high-rise height threshold | [Original 2019 definition](https://www.tnurbantree.tn.gov.in/wp-content/uploads/sites/110/2020/01/Com-Buldg-Deve-Rule-2019.pdf#page=9) |
| [513](https://www.stationeryprinting.tn.gov.in/extraordinary/2026/513_Ex_III_1a_2026.pdf) | Rule 2(105-B), self-certified building definition | [2024 insertion](https://www.stationeryprinting.tn.gov.in/extraordinary/2024/237_Ex_III_1a_2024.pdf) and [2025 substitution](https://www.stationeryprinting.tn.gov.in/extraordinary/2025/459_Ex_III_1a_2025.pdf) |
| [100](https://www.stationeryprinting.tn.gov.in/extraordinary/2024/100_Ex_III_1a_2024.pdf#page=1) | Rule 9(2), construction progress checks. Gazette 100 changes the non-high-rise threshold from above 12 m to above 14 m, with plinth and last-storey stages. | [Original rule](https://www.tnurbantree.tn.gov.in/wp-content/uploads/sites/110/2020/01/Com-Buldg-Deve-Rule-2019.pdf#page=21) |
| [100](https://www.stationeryprinting.tn.gov.in/extraordinary/2024/100_Ex_III_1a_2024.pdf#page=1), [101](https://www.stationeryprinting.tn.gov.in/extraordinary/2024/101_Ex_III_1a_2024.pdf#page=1) and [210](https://www.stationeryprinting.tn.gov.in/extraordinary/2024/210_Ex_III_1a_2024.pdf#page=1) | Rule 20(1), completion certificate requirement. The two March notices change the residential thresholds. The June notice adds a commercial-building exception. | [Original filing and exceptions](https://www.tnurbantree.tn.gov.in/wp-content/uploads/sites/110/2020/01/Com-Buldg-Deve-Rule-2019.pdf#page=26) |

The remaining changes include third-party procedure and Annexure XXVIII in Gazette 441, the other definitions and building parameters in Gazette 460, and Rule 6(1-A) and Annexure XXVI in Gazette 513.

Install English Tesseract language data and set `TESSDATA_PREFIX` to its directory if scanned-page diagnostics are needed. OCR pages are reported for review before their content can enter a snapshot.

### Evaluate retrieval

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --out results/pilot
```

This command compares BM25+, dense retrieval, fusion, dense reranking and hybrid reranking. It saves per-question rankings, stage timings and a JSON summary with the model and corpus identity. The 18 development questions cover the original building rules, three 2024 Gazette amendments and four CMDA or Greater Chennai Corporation publications.

On the 34-edition snapshot, hybrid search returned the labelled page in the top five for 16 of 18 questions. Cross-encoder reranking increased that to 17 of 18 and raised NDCG@5 from 0.827 to 0.896. All eight new source-lookup questions hit the top five with reranking. The broad Rule 4 paraphrase `TN-02` still missed. This run specifies a source edition for each question. Local results are under `results/inspection-source-evaluation/`.

On the original ten questions, the local three-source index held 498 passages. Fusion scored 0.80 Recall@5 and 0.726 NDCG@5. Adding the cross-encoder yielded 0.90 Recall@5 and 0.863 NDCG@5.

- The broad authorization paraphrase missed Rule 4 before reranking. Improve candidate generation for that question family and test against new paraphrases.
- The question about planning permission outside the Chennai Metropolitan Area ranked Annexure XIX ahead of the relevant Rule 5. This case needs a ranking improvement.

The measured run is under `results/pilot-three-sources/` in the local workspace.

#### Run the held-out benchmark locally

Use the official PDF snapshot and the locally cached BGE models. This benchmark runs without a Gemini API key.

```powershell
$env:QDRANT_URL = "http://localhost:6333"
$env:DATA_DIR = "data/processed"
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --dataset data/evaluation/held_out.jsonl --out results/held-out
```

For a faster run that measures BM25+, embeddings and fusion, add `--no-rerank` and use a different output directory. Open **Benchmarks → Retrieval** in Streamlit or read `summary.json` for aggregate scores, `rankings.jsonl` for per-question citation rankings, and `dispositions.jsonl` for date and source eligibility checks.

[held_out.jsonl](data/evaluation/held_out.jsonl) contains 34 cases labelled against snapshot `c6f3e37d40248555a35f1e83`. Its evidence references use the edition IDs in the [pilot source register](data/manifests/pilot.json) and one-based PDF page numbers. Each expected answer is scoped to the cited text and the date, where provided.

| Cases | Input | Expected result |
| --- | --- | --- |
| 16 cross-document retrieval | Question and state | Find the required evidence pages across eligible editions. Three questions require evidence from two editions. |
| 4 named Chennai references | Question and explicitly named edition | Find the relevant page in the selected CMDA or GCC reference. |
| 8 date-sensitive answers | Provision ID and as-of date | Select the correct version and cite supporting pages. Each pair spans a change date. |
| 6 evidence gaps | Project question and assessment scope, or provision ID and date | Explain the missing evidence or report the date outside the verified history. |

The runner sends `query` and `scope` to retrieval, and `provision_id` and `as_of` to the provision history lookup. Ranking comparisons disable exact-clause promotion and score the first five distinct edition-page citations. `all_evidence` measures how often those five citations cover every required source page or its listed equivalent. Date checks compare the expected version start and required citations. Evidence-gap checks measure whether project assessment rejects the scope because it has zero eligible sources. Generated answer quality and model-judged abstention require a separate evaluation.

The dataset has been checked against the active snapshot and the original PDFs. It shares no labelled edition-page pairs with the development set.

In the local run, cross-document Recall@5 rose from **0.750** with fusion to **0.938** with reranking. Reranking covered every required page for 15 of 16 cross-document questions and all four named-source questions. All nine provision-history checks passed, and the source guard blocked all five unsupported assessments. The reviewed results in `results/held-out-reviewed/` reuse the original rankings with the Form I page accepted as equivalent evidence for `HO-09`. The remaining cross-document miss, `HO-12`, asks for late-possession interest under the central Act and its rate under the state rules.

The plan records the saved candidate ranks for `HO-12` and the development miss `TN-02`. Cases used to tune retrieval will become regression cases. A fresh final test set will measure tuned performance. [Retrieval diagnosis](PROJECT_PLAN.md#retrieval-diagnosis-and-task-decomposition)

## Evaluate the single-agent answer baseline

The [20-case answer set](data/evaluation/answers.jsonl) reuses 15 previously reviewed source questions and five assessment cases that expect abstention. It records required findings, one-based PDF pages and expected evidence gaps. Treat this as a development benchmark. An independent final answer set is still needed.

With Qdrant and the configured Ollama model running, enable the four pilot editions for local generation and run from the repository root.

```powershell
$env:QDRANT_URL = "http://127.0.0.1:6333"
$env:LLM_PROVIDER = "ollama"
$env:LLM_MODEL = "qwen3.5:9b-q4_K_M"
$env:OLLAMA_SOURCE_EDITIONS = '["rera-2016-central","tn-rera-2017-original","tncdbr-2019-original","tn-town-country-planning-act-cmda"]'
.\.venv\Scripts\python.exe -m scripts.evaluate_answers --out results/answer-eval/a1
```

Choose a new output directory for each run. Use `--case AN-06` for a smoke test. A1 performs one search and at most one model call, with the same source eligibility and retrieval configuration available to the agent workflow. The model receives the question, scope and retrieved passages. The expected findings and citation pages stay in the review data.

To benchmark with OpenRouter or Groq, use the hosted provider settings in a fresh terminal and approve the four pilot editions in `CLOUD_SOURCE_EDITIONS`. The summary records provider, model ID, Ollama digest when available, snapshot, enabled editions, observed abstentions, cited gold pages and latency. Hosted model IDs may point to updated builds over time.

To score answer quality, copy `answers.jsonl` to `reviewed.jsonl`. Fill `manual_review.finding_verdicts` in generated order with `supported`, `relevant` and `citation_correct` booleans. Set `required_findings_covered` to the one-based indexes covered. For expected abstentions, set `expected_gap_explained` to a boolean. Use empty lists when no findings apply, then run `python -m scripts.score_answers path/to/reviewed.jsonl`. Page matches alone do not establish that a claim is correct.

### Run the A2 multi-agent comparison

Keep the same model and source settings used for A1, then run the same dataset through LangGraph.

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_answers --configuration A2 --out results/answer-eval/a2
.\.venv\Scripts\python.exe -m scripts.compare_answer_runs results/answer-eval/a1 results/answer-eval/a2
```

A2 uses the planner, worker-specific searches and deterministic synthesis. Citation membership and source eligibility still apply. Claim judging, report review and retries are disabled for this benchmark. The saved events show task dispatch, worker outputs and actual model calls. Compare runs with matching snapshot, provider, model, enabled editions, dataset hash and case IDs.

### Run the A3 judged comparison

A3 enables claim judging and final report review. Every worker gets one attempt. The benchmark counts model calls for both review stages, including calls that fail.

Local model runs can wait for Ollama, local Qdrant and the Streamlit response without an application deadline. Ollama has its own model-loading watchdog. Its server environment accepts `OLLAMA_LOAD_TIMEOUT=0` for an unlimited load wait. [Ollama model-loading settings](https://github.com/ollama/ollama/blob/v0.40.22/envconfig/config.go#L1365)

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_answers --configuration A3 --out results/answer-eval/a3
.\.venv\Scripts\python.exe -m scripts.compare_answer_runs results/answer-eval/a2-rerun results/answer-eval/a3
```

The saved OpenRouter comparison and planner replay are summarized in the [answer review](data/evaluation/openrouter-answer-review.md). Multi-agent benchmark exports now include worker drafts in generated order with claim IDs and cited passage IDs so excluded findings can be reviewed against the snapshot.

### Run the A4 recovery comparison

With the same provider, model and retrieval settings, run the full 20-case set for A3 and A4. A4 enables targeted worker retries with at most three attempts per task. A planner failure occurs before dispatch and has no worker to retry.

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_answers --configuration A3 --out results/answer-eval/a3-natural
.\.venv\Scripts\python.exe -m scripts.evaluate_answers --configuration A4 --out results/answer-eval/a4-natural
.\.venv\Scripts\python.exe -m scripts.compare_answer_runs results/answer-eval/a3-natural results/answer-eval/a4-natural
```

For a controlled timeout, pass `--inject-timeout legal` to both commands and use new output directories. The benchmark injects a timeout before the legal worker's first retrieval in cases that dispatch it. The comparison requires matching injection settings.

The summary counts first-attempt task failures, retried tasks and recovered tasks by failure origin. A task recovers when a retry clears its task gap. The summary also reports recovered tasks that contribute a new finding to the final answer and first-attempt accepted findings that keep their text and citations in final answers on cases with retries. Retry call cost counts retry worker and claim-judge calls. The paired comparison also gives the difference in total calls, which includes planner and final-review variation. Use the manual rubric to assess the recovered findings.

### Current coverage

- Original-edition lookup uses BGE embeddings, Qdrant, BM25+, reciprocal rank fusion and a BGE cross-encoder. BM25+ uses the same keyword retrieval pattern and preserves positive scores for matches in the small fixture corpus.
- The provision history tracks selected versions of ten provisions. Broader amendment reconciliation and a reviewed project-assessment corpus are pending. The pilot's assessment guard blocks requests that have zero reviewed sources in scope. The official corpus covers building and legal domains. The safety worker uses fictional evidence in the fault lab.
- Ollama supports local generation with an installed model tag and approved local source editions. OpenRouter, Groq and Gemini support hosted generation with a provider key, a model ID and approved cloud editions. Synthetic fixtures exercise all six workflow stages without credentials.
- Each finding has its own evidence and relevance decision. The workflow keeps accepted findings, excludes irrelevant ones and retries unresolved claims within the worker's attempt budget. The execution timeline includes claim IDs and verdicts. [Answer evaluation plan](PROJECT_PLAN.md#p1--evaluate-and-improve-answers)
- Before finalizing, a report-level review checks for contradictions, unanswered parts and missing facts. Conflicting findings are withheld, and unrelated accepted findings can appear in a partial report. An unavailable review is shown as a gap. The CLI prints LangGraph events during execution. FastAPI returns the completed run, and Streamlit displays the saved timeline. Live event streaming to Streamlit, asynchronous jobs and human clarification are pending.
