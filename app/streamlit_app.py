from datetime import date
import os
from pathlib import Path
import sys
from urllib.parse import urlencode

import httpx
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.benchmarks import benchmarks
from app.design import banner, theme
from src.agents.sources import HOSTED_REPORT_EDITIONS as REPORT_EDITIONS
from src.schemas import Scope

API = os.environ.get("CONSTRUCTION_API_URL", "http://127.0.0.1:8000")


def request(method, route, body=None, *, content=None):
    try:
        timeout = None if route.split("?")[0] in {"/v1/runs", "/v1/search", "/v1/demo/scenarios",
                                                 "/v1/uploads"} else 120
        response = httpx.request(method, API + route, json=body, content=content, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        try:
            detail = error.response.json().get("detail")
        except ValueError:
            detail = None
        st.error(detail if isinstance(detail, str) else f"The research API returned HTTP {error.response.status_code}.")
        st.stop()
    except httpx.HTTPError as error:
        st.error(str(error))
        st.stop()


@st.cache_data(ttl=120, show_spinner=False)
def hosted_models(api, provider):
    return request("GET", f"/v1/models/{provider}")


def citation(item, workspace=None):
    st.caption(f"{item['title']} · {item['provision']} · {item['edition']}")
    if item["edition"].startswith("upload-"):
        st.caption("Uploaded PDF")
    elif item.get("reference_only"):
        st.caption("Reference edition")
    for span in item["spans"]:
        label = f"PDF page {span['page']}"
        if span["printed_page"]:
            label += f" · printed page {span['printed_page']}"
        url = span["url"]
        if url.startswith("/v1/uploaded-documents/"):
            if workspace:
                st.caption(label)
                if span["excerpt"]:
                    st.text(span["excerpt"])
                continue
            url = API + url
        elif item["synthetic"]:
            url = f"{API}/v1/fixture-documents/{item['edition']}#page={span['page']}"
        st.link_button(label, url)
        if span["excerpt"]:
            st.text(span["excerpt"])


def run_report(run, workspace=None):
    report = run["report"]
    if report is None:
        st.info("This run has no completed report yet.")
        return
    st.header(report["title"])
    failed = report["status"] == "failed"
    st.subheader(report["status"].capitalize())
    if failed:
        st.error("A technical error prevented verification. Check the execution timeline before retrying.")
    details = []
    scope = report.get("scope", {})
    if scope.get("mode") == "project_assessment":
        details.append(f"Project assessment · {scope['state']} · {scope['as_of']}")
    elif scope:
        details.append("Source lookup")
    if report.get("duration_seconds") is not None:
        details.append(f"Generated in {report['duration_seconds']:.2f} s")
    if report.get("model"):
        details.append(f"{PROVIDERS.get(report['provider'], report['provider'])} · {report['model']}")
    if details:
        st.caption(" · ".join(details))
    for finding in report["findings"]:
        st.write(finding["topic"].capitalize())
        st.text(finding["text"])
        with st.expander("Sources"):
            for item in finding["citations"]:
                citation(item, workspace)
    if report["gaps"]:
        st.markdown("**Unresolved issues**" if failed else "**What remains unanswered**")
    for gap in report["gaps"]:
        st.warning(f"{gap['topic'].capitalize()} — {gap['reason']}")
    if report.get("missing_facts"):
        st.markdown("**Additional information needed**")
        for fact in report["missing_facts"]:
            st.text(fact)
    with st.expander("Execution timeline"):
        st.dataframe([{key: event[key] for key in ("node", "task_id", "claim_id", "attempt", "status",
                                                   "reason", "retrieval_query") if key in event}
                      for event in run["events"]], hide_index=True)


def suggest(text):
    st.session_state["question"] = text
    st.session_state.pop("research_run", None)
    st.session_state.pop("lookup-Research assistant", None)


def suggestions(edition, is_upload, fixture):
    if fixture:
        examples = [("apartment", "Which permit is required?"), ("assignment", "When is registration needed?"),
                    ("local_fire_department", "Which fire safety rules apply?")]
    elif is_upload:
        examples = [("event", "What deadlines does this document specify?"),
                    ("assignment", "What obligations does this document impose?"),
                    ("payments", "Which payment terms are stated in this document?")]
    else:
        examples = [
            ("domain", "How long is a permit valid under Rule 14 of the original Tamil Nadu building rules?"),
            ("gavel", "When can work be stopped under Section 57 of the Planning Act?"),
            ("assignment", "Which form does Rule 37 of the Tamil Nadu RERA rules require for a complaint?")
        ]
        if edition != "All indexed editions":
            examples = [("menu_book", "What is the scope of this document?"),
                        ("event", "What time limits are stated in this edition?"),
                        ("checklist", "What approvals does this edition require?")]
    st.subheader("Suggested questions")
    with st.container(key="suggestions"):
        for column, (icon, text) in zip(st.columns(3), examples):
            column.button(text, icon=f":material/{icon}:", on_click=suggest, args=(text,), width="stretch")


@st.cache_resource(show_spinner="Loading the official library…")
def official_library():
    from src.hosted import load_official
    return load_official(Path(__file__).with_name("corpus.json.gz"))


def clear_session():
    st.session_state.clear()
    # Explicit values also reset the browser's copy of each widget on rerun.
    st.session_state["visitor_key"] = ""
    st.session_state["question"] = ""
    st.session_state["playground_question"] = ""


def clear_key():
    st.session_state["visitor_key"] = ""
    st.session_state.pop("catalogue", None)


def credentials():
    from src.hosted import model_catalogue
    with st.sidebar:
        st.divider()
        st.markdown("**Your model**")
        provider = st.selectbox("Provider", ["openrouter", "groq", "ollama_cloud"], format_func=PROVIDERS.get,
                                key="hosted_provider", on_change=clear_key)
        url = {"openrouter": "https://openrouter.ai/settings/keys", "groq": "https://console.groq.com/keys",
               "ollama_cloud": "https://ollama.com/settings/keys"}[provider]
        token = st.text_input("API key", type="password", key="visitor_key", placeholder="Paste your key",
                              on_change=lambda: st.session_state.pop("catalogue", None)).strip()
        if token and not (token.isascii() and token.isprintable() and " " not in token):
            st.warning("Check the key for spaces or unexpected characters.")
            token = ""
        st.caption(f"[Get your {PROVIDERS[provider]} key]({url}) · Session only")
        if st.button("Load models", disabled=not token, icon=":material/refresh:", width="stretch"):
            st.session_state["catalogue"] = model_catalogue(provider, token)
        models = st.session_state.get("catalogue", [])
        if "catalogue" in st.session_state and not models:
            st.warning("Check your key or type a model ID in Research assistant.")
        st.button("Clear session", on_click=clear_session, icon=":material/delete_outline:", width="stretch",
                  help="Remove the key, uploaded PDFs, searches and reports for this session.")
    return provider, token, models


PROVIDERS = {"ollama": "Ollama", "ollama_cloud": "Ollama Cloud", "openrouter": "OpenRouter",
             "groq": "Groq", "gemini": "Gemini"}
PAGES = {
    "Research assistant": ("search", "Research Tamil Nadu law", "Ask about building rules, planning permissions or RERA. Check the cited pages in each answer."),
    "Saved reports": ("bookmark", "Saved reports", "Find past research by question or date and reopen its source pages."),
    "Document library": ("library_books", "Document library", "Browse indexed editions or add a searchable PDF."),
    "Provision history": ("history", "Provision history", "Check a tracked provision and the amendments recorded for a particular date."),
    "Retrieval playground": ("manage_search", "Retrieval playground", "Inspect the passages that search finds before a model writes an answer."),
    "Benchmarks": ("bar_chart", "Benchmarks", "Explore saved benchmark runs and inspect cases that need review."),
    "How to use": ("help_outline", "How to use", "Start with a question, then check the evidence behind the answer."),
    "Ollama setup": ("computer", "Ollama setup", "Choose where your model runs and test it with a suggested question."),
    "Fault injection lab": ("science", "Fault injection lab", "Test recovery against synthetic sources.")
}


def ollama_guide(hosted):
    st.caption("This workspace uses Ollama Cloud." if hosted else "This workspace connects to local Ollama.")
    local, cloud = st.tabs(["Local Ollama", "Ollama Cloud"], default="Ollama Cloud" if hosted else "Local Ollama")
    with local:
        st.subheader("Run on your computer")
        st.write("1. Start Docker Desktop and Qdrant. For an existing Ollama container, start it in Docker Desktop. "
                 "For a native installation, open [Ollama](https://ollama.com/download).")
        st.code("docker compose up -d qdrant\nInvoke-RestMethod http://127.0.0.1:11434/api/tags | Select-Object -ExpandProperty models", language="powershell")
        st.write("2. If the list is empty, download a local model. Run the command below in the Ollama container’s "
                 "Exec tab or in a terminal with the native Ollama CLI.")
        st.code("ollama pull qwen3.5:9b-q4_K_M", language="bash")
        st.write("3. Open your local Research assistant, choose **Ollama** and the installed model. "
                 "If unavailable, check port 11434 and select **Refresh models**. Cloud tags are excluded.")
        st.caption("Local generation needs no API key. For official sources, check OLLAMA_SOURCE_EDITIONS in .env.")
    with cloud:
        st.subheader("Use the hosted app")
        st.write("1. Sign in to Ollama and [create an API key](https://ollama.com/settings/keys). "
                 "The hosted server cannot access the Ollama installation on your computer.")
        st.write("2. Choose **Ollama Cloud** in the hosted sidebar, paste your key and click **Load models**. "
                 "Choose a chat model in Research assistant. The model list is public. Your first report tests the key.")
        st.write("3. Ollama receives the question and retrieved excerpts. Account limits apply. "
                 "Download reports before choosing **Clear session**.")
        st.caption("Cloud models can return invalid JSON. The app checks every response. Try another model if validation fails. "
                   "[Ollama Cloud documentation](https://docs.ollama.com/cloud)")
    st.subheader("Test your setup")
    st.write("Select **All indexed editions**, pick the Rule 14 suggested question and click **Generate report**. "
             "Open **Sources** to check the cited page. **Search sources** works without a model.")


def help_page(hosted):
    st.subheader("Start a search")
    st.write("Select **Research assistant**. Pick a suggested question to fill the box, edit the wording, then choose "
             "**Search sources** to open passages without calling a model. Use an Act name, section number or rule number when you know it.")
    st.subheader("Generate a report")
    if hosted:
        st.write("Choose OpenRouter, Groq or Ollama Cloud in the sidebar and enter your own key. Select **Load models**, then pick a model "
                 "or enter its exact ID. Choose a model with structured JSON output. A report can use several calls billed to your account.")
        st.write("The Streamlit server handles your key for this session. Your provider receives the question and selected excerpts. "
                 "Use **Clear session** to remove the key, PDFs and reports. Refreshing the tab also starts a new session.")
    else:
        st.write("Choose an installed Ollama model or a configured provider. Saved reports are available after a refresh.")
    st.write("Leave **All indexed editions** selected for questions covering both the central RERA Act and Tamil Nadu rules. "
             "For a single source, pick its title. Use **Generate report** and open **Sources** to check the wording, page and edition.")
    st.subheader("Work with a PDF")
    st.write("In **Document library**, upload a PDF with selectable text and choose **Index PDF**. Return to Research assistant "
             "and check the selected title. Allow excerpts only if you agree to share them with the selected provider.")
    st.subheader("Check the result")
    st.write("**Complete** means the workflow found no open gaps. **Partial** shows unresolved questions alongside findings. "
             "**Abstained** means the evidence was insufficient. For **Failed**, check the timeline, model access and available quota.")
    st.write("Use **Provision history** for tracked dates. Project assessments require verified applicability in Tamil Nadu. "
             "Check the cited edition and any later amendments before relying on an answer.")
    st.write("**Benchmarks** shows prior experiments. Choose **Needs review** to see missing citations and unexpected outcomes.")


def main(hosted=False):
    st.set_page_config(page_title="ConstructionLaw AI · Tamil Nadu", page_icon="⚖️", layout="wide")
    theme()
    workspace = None
    provider, token, models = None, "", []
    if hosted:
        from src.hosted import HostedWorkspace
        if "workspace" not in st.session_state:
            try:
                st.session_state.workspace = HostedWorkspace(official_library())
            except (ValueError, OSError, KeyError):
                st.error("Official library unavailable. Prepare app/corpus.json.gz using the hosting instructions.")
                st.stop()
        workspace = st.session_state.workspace
        status = {"fixture": False, "demo_enabled": False}
    else:
        status = request("GET", "/ready")
    pages = [p for p in PAGES if p != "Fault injection lab" or status["demo_enabled"]]
    page = st.sidebar.radio("Workspace", pages, label_visibility="collapsed",
                            format_func=lambda p: f":material/{PAGES[p][0]}:  {p}")
    if hosted:
        provider, token, models = credentials()
    else:
        st.sidebar.divider()
        st.sidebar.caption("Local workspace · Tamil Nadu")
        if status["fixture"]:
            st.info("Synthetic documents and simulated model")
    _, title, description = PAGES[page]
    banner(title, description)
    if page == "Benchmarks":
        benchmarks(hosted)
        return
    if page == "How to use":
        help_page(hosted)
        return
    if page == "Ollama setup":
        ollama_guide(hosted)
        return
    if page in {"Research assistant", "Retrieval playground"}:
        documents = workspace.documents() if hosted else request("GET", "/v1/documents")
        if not documents:
            st.info("Upload a PDF in Document library to start searching.")
            st.stop()
        by_edition = {doc["edition"]: doc for doc in documents}
        editions = ["All indexed editions", *sorted(by_edition, key=lambda value: not value.startswith("upload-"))]
        last_upload = st.session_state.get("last_uploaded_edition")
        research = page == "Research assistant"
        with_model = research and not status["fixture"]
        if with_model:
            controls = st.columns([1.2, 1] if hosted else [1.4, .75, 1])
        else:
            controls = [st.container()]
        edition = controls[0].selectbox("Source edition", editions,
            index=editions.index(last_upload) if last_upload in editions else 0,
            format_func=lambda value: by_edition.get(value, {}).get("title", value))
        is_upload = edition.startswith("upload-")
        model = None
        if with_model and not hosted:
            options = request("GET", "/v1/models")
            if options:
                providers = list(options)
                default = "ollama" if is_upload and "ollama" in options else status.get("model_provider")
                provider = controls[1].selectbox("Provider", providers, index=providers.index(default) if default in providers else 0,
                                                key="upload-provider" if is_upload else "research-provider", format_func=PROVIDERS.get)
                models = options[provider]
                if provider in {"openrouter", "groq"}:
                    models = hosted_models(API, provider) or models
            else:
                st.info("Answer generation is unavailable. You can still search the source passages.")
        if with_model and provider:
            preferred = status.get("model_name")
            model = controls[-1].selectbox("Model", models, index=models.index(preferred) if preferred in models else
                (0 if provider == "ollama" and models else None), accept_new_options=provider != "ollama",
                key="ollama-offline" if provider == "ollama" and not models else f"model-id-{provider}",
                placeholder="Select a local model" if provider == "ollama" else "Select or enter a model ID")
            model = model.strip() if model else None
            if provider == "ollama" and not models:
                st.warning("No local models found. Start Ollama, check the installed models, then refresh. See Ollama setup in the sidebar.")
                st.button("Refresh models", icon=":material/refresh:")
            if provider == "ollama_cloud":
                st.caption("Ollama Cloud processes your question and excerpts online. See Ollama setup for instructions.")

        scoped = {"edition": None if edition == editions[0] else edition, "state": "IN-TN"}
        if not is_upload and not status["fixture"] and st.toggle("Assess a project as of a specific date",
                help="Only verified Tamil Nadu and central sources covering the selected date qualify."):
            as_of = st.date_input("Assessment date", value=date.today())
            if not as_of:
                st.stop()
            scoped.update(mode="project_assessment", as_of=as_of.isoformat())
            st.caption("Tamil Nadu · Requires verified applicability on the selected date.")
        if hosted and not is_upload and scoped["edition"] and edition not in REPORT_EDITIONS:
            st.info("This edition supports source search only. Choose a report-enabled edition for generation.")
        hosted_upload = is_upload and provider not in {None, "ollama"}
        with st.form(f"research-{page}"):
            query = st.text_area("Research question", max_chars=1000, height=115,
                                 placeholder="Ask about a permit, a buyer’s rights or a specific provision…",
                                 key="question" if research else "playground_question").strip()
            allow_hosted_upload = hosted_upload and st.checkbox("Allow this provider to use excerpts from this PDF",
                                                                key=f"share-{edition}-{provider}")
            with st.container(horizontal=True, vertical_alignment="center"):
                generate = research and st.form_submit_button("Generate report", type="primary", icon=":material/auto_awesome:",
                    disabled=not (status["fixture"] or provider) or (provider == "ollama" and not model) or (hosted and not is_upload and
                        bool(scoped["edition"]) and edition not in REPORT_EDITIONS))
                search_sources = st.form_submit_button("Search sources", icon=":material/search:")
            if hosted and research:
                st.caption("Search without a key. For reports, add your key in the sidebar. Your provider receives the question and excerpts and may charge for calls.")
        lookup_key = f"lookup-{page}"
        if (generate or search_sources) and len(query) < 3:
            st.warning("Enter a research question with at least three characters.")
        elif generate and hosted and not token:
            st.warning("Enter your API key in the sidebar to generate a report.")
        elif generate and provider and not model:
            st.warning("Select a model or enter its ID.")
        elif generate and hosted_upload and not allow_hosted_upload:
            st.warning("Allow sending excerpts for this report or use source search.")
        elif generate:
            st.session_state.pop("research_run", None)
            st.session_state.pop(lookup_key, None)
            with st.spinner("Researching the selected sources…", show_time=True):
                if hosted:
                    run = workspace.generate(query, Scope(**scoped), provider, model, token, allow_hosted_upload)
                else:
                    selection = {"provider": provider, "model": model} if provider else None
                    run = request("POST", "/v1/runs", {"query": query, "scope": scoped, "model": selection,
                                                       "allow_hosted_upload": allow_hosted_upload})
            st.session_state["research_run"] = (scoped, run)
        elif search_sources:
            st.session_state.pop(lookup_key, None)
            if research:
                st.session_state.pop("research_run", None)
            with st.spinner("Searching the selected sources…", show_time=True):
                lookup = workspace.lookup(query, Scope(**scoped)) if hosted else request(
                    "POST", "/v1/search", {"query": query, "scope": scoped})
            st.session_state[lookup_key] = (query, scoped, lookup)
        if research and (saved := st.session_state.get("research_run")) and saved[0] == scoped:
            run_report(saved[1], workspace)
        elif (saved_lookup := st.session_state.get(lookup_key)) and saved_lookup[1] == scoped:
            question, _, lookup = saved_lookup
            st.subheader("Search results")
            st.caption(question)
            for warning in lookup["warnings"]:
                st.warning(warning)
            if not research:
                st.caption("Select a stage to inspect its five highest-ranked passages.")
                stages = [key for key, rows in lookup["rankings"].items() if rows and
                          not (hosted and key == "fused")]
                if stages:
                    stage = st.selectbox("Search stage", stages)
                    for identifier, score in lookup["rankings"][stage][:5]:
                        item = lookup["citations"][identifier]
                        with st.expander(f"{item['provision']} · {score:.4f}"):
                            citation(item, workspace)
                    with st.expander("Stage times in milliseconds"):
                        st.json(lookup["ms"])
            else:
                for identifier in lookup["result"]:
                    item = lookup["citations"][identifier]
                    with st.expander(f"{item['provision']} · {item['title']}", expanded=identifier == lookup["result"][0]):
                        citation(item, workspace)
            if not lookup["result"]:
                st.info("No passages matched. Try a section number or a different edition.")
        elif research:
            suggestions(edition, is_upload, status["fixture"])
            st.caption("Tip  ·  Include the Act or rule name and the relevant date. Open Sources to verify each finding.")
    elif page == "Saved reports":
        if hosted:
            st.caption("Reports are held in this session. Download a copy before clearing the session or refreshing.")
            reports = {key: value["report"] for key, value in reversed(workspace.reports.items())}
        else:
            reports = {item["run_id"]: item for item in request("GET", "/v1/runs")}
        if not reports:
            st.info("Generated reports will appear here.")
        else:
            term = st.text_input("Search reports by heading or date").strip().casefold()
            reports = {key: item for key, item in reports.items()
                       if term in item["title"].casefold() or term in item["created_at"][:10]}
            if not reports:
                st.info("No matching reports.")
                st.stop()
            selected = st.selectbox("Report", list(reports), format_func=lambda identifier:
                                    f"{reports[identifier]['title']} · "
                                    f"{reports[identifier]['created_at'][:19].replace('T', ' ')} UTC")
            run = workspace.reports[selected] if hosted else request("GET", f"/v1/runs/{selected}")
            run_report(run, workspace)
            if hosted:
                import json
                st.download_button("Download report", json.dumps(run["report"], indent=2, ensure_ascii=False),
                                   "research-report.json", "application/json")
    elif page == "Document library":
        if hosted:
            st.caption("PDFs are processed on this server for your session. Only share documents you can upload here.")
        with st.form("pdf-upload", clear_on_submit=True):
            pdf = st.file_uploader("Upload PDF", type=["pdf"], help="Up to 20 MiB. Choose a PDF with selectable text.")
            upload = st.form_submit_button("Index PDF")
        if upload:
            if pdf is None:
                st.warning("Choose a PDF to index.")
            elif pdf.size > 20 * 1024 * 1024:
                st.warning("Choose a PDF no larger than 20 MiB.")
            else:
                with st.spinner("Indexing the PDF…", show_time=True):
                    if hosted:
                        try:
                            edition = workspace.upload(pdf.name, pdf.getvalue())
                        except (RuntimeError, ValueError) as error:
                            st.error(str(error))
                            st.stop()
                        index = workspace.uploads[edition][0].snapshot
                        indexed = {"edition": edition, "title": index.sources[edition].title,
                                   "chunks": len(index.passages), "warnings": index.warnings}
                    else:
                        indexed = request("POST", f"/v1/uploads?{urlencode({'filename': pdf.name})}", content=pdf.getvalue())
                st.session_state["last_uploaded_edition"] = indexed["edition"]
                st.success(f"Indexed {indexed['title']} · {indexed['chunks']} passages. Select it in Research assistant.")
                for warning in indexed["warnings"]:
                    st.warning(warning if hosted else warning.partition(": ")[2])
        documents = workspace.documents() if hosted else request("GET", "/v1/documents")
        if documents:
            term = st.text_input("Find a document", placeholder="Search by title or authority").casefold()
            rows = []
            for doc in documents:
                if term not in (doc["title"] + " " + doc["authority"]).casefold():
                    continue
                row = {"Title": doc["title"], "Authority": doc["authority"], "Passages": doc["chunks"]}
                if hosted:
                    enabled = doc["edition"] in REPORT_EDITIONS or doc["edition"].startswith("upload-")
                    row["Reports"] = "Enabled" if enabled else "Search only"
                rows.append(row)
            st.dataframe(rows, hide_index=True, width="stretch")
            if hosted:
                for edition, (search, content) in workspace.uploads.items():
                    name = search.snapshot.sources[edition].title
                    st.download_button(f"Download {name}", content, name, "application/pdf", key=edition)
    elif page == "Provision history":
        if hosted:
            histories = [{"id": h.id, "label": h.label, "checked_through": h.checked_through.isoformat()}
                         for h in workspace.histories.values() if h.first_source.edition in workspace.official.snapshot.sources]
        else:
            histories = request("GET", "/v1/provisions")
        if not histories:
            st.info("This snapshot has no tracked provision histories.")
        else:
            history = st.selectbox("Provision", histories, format_func=lambda item: item["label"])
            as_of = st.date_input("As-of date", value=date.fromisoformat(history["checked_through"]),
                                 key=f"provision-date-{history['id']}")
            if as_of is None:
                st.info("Choose a date to view the provision.")
                st.stop()
            report = workspace.history(history["id"], as_of) if hosted else request("GET", f"/v1/provisions/{history['id']}?as_of={as_of.isoformat()}")
            st.caption(f"{report['scope_note']} Sources checked through {report['checked_through']}.")
            if version := report["version"]:
                dates = f"From {version['effective_from']}"
                if version["effective_to_exclusive"]:
                    dates += f" until {version['effective_to_exclusive']} (exclusive)"
                st.subheader(dates)
                if "text" in version:
                    st.write(version["text"])
                    for source in version["citations"]:
                        st.link_button(f"{source['title']} · PDF page {source['page']}", source["url"])
                    if version["authority_url"]:
                        st.link_button("Publication date basis", version["authority_url"])
                else:
                    st.table([{"Offence": row["offence"], "Maximum compounding amount": row["maximum"]}
                              for row in version["rows"]])
                    st.write(version["proviso"])
                    st.link_button("Original table", version["base_citation"]["url"])
                    st.link_button("Original commencement", version["commencement_citation"]["url"])
                    for amendment in version["applied_amendments"]:
                        st.write(f"Row removed on {amendment['effective_on']} · " +
                                 ", ".join(amendment["removed_rows"]))
                        st.link_button("Amending Gazette", amendment["citation"]["url"])
                        if amendment["authority_url"]:
                            st.link_button("Publication date basis", amendment["authority_url"])
            else:
                st.warning(report["reason"])
                if source := report.get("citation"):
                    st.link_button("Source notice", source["url"])
    elif page == "Fault injection lab":
        scenarios = {"Clean run": "none", "Worker timeout once": "timeout_once",
                     "Unsupported claim once": "unsupported_once",
                     "Persistent unsupported claim": "unsupported_persistent"}
        selected = st.selectbox("Scenario", list(scenarios))
        if st.button("Run scenario"):
            st.session_state["fault_run"] = request("POST", "/v1/demo/scenarios", {"fault": scenarios[selected]})
        if "fault_run" in st.session_state:
            run_report(st.session_state["fault_run"])


if __name__ == "__main__":
    main()
