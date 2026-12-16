from datetime import date
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import httpx
import streamlit as st

st.set_page_config(page_title="ConstructionLaw AI", layout="wide")
st.title("ConstructionLaw AI")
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


def citation(item):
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
            url = API + url
        elif item["synthetic"]:
            url = f"{API}/v1/fixture-documents/{item['edition']}#page={span['page']}"
        st.link_button(label, url)
        if span["excerpt"]:
            st.text(span["excerpt"])


def run_report(run):
    report = run["report"]
    if report is None:
        st.info("This run has no completed report yet.")
        return
    st.header(report["title"])
    st.subheader(report["status"].capitalize())
    details = []
    if report.get("duration_seconds") is not None:
        details.append(f"Generated in {report['duration_seconds']:.2f} s")
    if report.get("model"):
        details.append(f"{report['provider']} · {report['model']}")
    if details:
        st.caption(" · ".join(details))
    for finding in report["findings"]:
        st.write(finding["topic"].capitalize())
        st.text(finding["text"])
        with st.expander("Sources"):
            for item in finding["citations"]:
                citation(item)
    for gap in report["gaps"]:
        st.warning(f"{gap['topic'].capitalize()} — {gap['reason']}")
    if report.get("missing_facts"):
        st.write("Missing facts", report["missing_facts"])
    st.subheader("Execution timeline")
    st.dataframe([{key: event[key] for key in ("node", "task_id", "claim_id", "attempt", "status", "reason") if key in event}
                  for event in run["events"]], hide_index=True)


status = request("GET", "/ready")
if status["fixture"]:
    st.info("Synthetic documents and simulated model")
pages = ["Research assistant", "Saved reports", "Document library", "Provision history",
         "Retrieval playground", "Evaluation"]
if status["demo_enabled"]:
    pages.append("Fault injection lab")
page = st.sidebar.radio("Workspace", pages)

if page in {"Research assistant", "Retrieval playground"}:
    documents = request("GET", "/v1/documents")
    if not documents:
        st.info("Upload a PDF in Document library to start searching.")
        st.stop()
    by_edition = {doc["edition"]: doc for doc in documents}
    editions = ["All indexed editions", *sorted(by_edition, key=lambda value: not value.startswith("upload-"))]
    last_upload = st.session_state.get("last_uploaded_edition")
    edition = st.selectbox("Source edition", editions, index=editions.index(last_upload) if last_upload in editions else 0,
                           format_func=lambda value:
                           by_edition[value]["title"] if value.startswith("upload-") else value)
    is_upload = edition.startswith("upload-")
    provider, models = None, []
    if page == "Research assistant" and not status["fixture"]:
        options = request("GET", "/v1/models")
        if not options["ollama"]:
            options.pop("ollama")
        if options:
            providers = list(options)
            default = "ollama" if is_upload and "ollama" in options else status.get("model_provider")
            provider = st.selectbox("Provider", providers, index=providers.index(default) if default in providers else 0,
                                    key="upload-provider" if is_upload else "research-provider",
                                    format_func={"ollama": "Ollama", "openrouter": "OpenRouter",
                                                 "groq": "Groq", "gemini": "Gemini"}.__getitem__)
            models = options[provider]
            if provider in {"openrouter", "groq"}:
                models = hosted_models(API, provider) or models
        else:
            st.info("Answer generation is unavailable. You can still search the source passages.")
    with st.form(f"research-{page}"):
        query = st.text_area("Research question", max_chars=1000).strip()
        model = None
        if provider == "ollama":
            preferred = status.get("model_name")
            model = st.selectbox("Model", models, index=models.index(preferred) if preferred in models else 0)
        elif provider:
            preferred = status.get("model_name")
            model = st.selectbox("Model", models, index=models.index(preferred) if preferred in models else None,
                                 accept_new_options=True, key=f"model-id-{provider}",
                                 placeholder="Select a model or type its ID")
            model = model.strip() if model else None
        hosted_upload = is_upload and provider not in {None, "ollama"}
        allow_hosted_upload = hosted_upload and st.checkbox(
            "Allow this provider to use excerpts from this PDF",
            key=f"share-{edition}-{provider}")
        generate = page == "Research assistant" and st.form_submit_button(
            "Generate report", type="primary", disabled=not (status["fixture"] or provider))
        search_sources = st.form_submit_button("Search sources")
    scoped = {"edition": None if edition == editions[0] else edition, "state": "IN-TN"}
    lookup_key = f"lookup-{page}"
    if (generate or search_sources) and len(query) < 3:
        st.warning("Enter a research question with at least three characters.")
    elif generate and provider and not model:
        st.warning("Enter a model ID from the selected provider.")
    elif generate and hosted_upload and not allow_hosted_upload:
        st.warning("Choose Ollama or allow sending excerpts for this report.")
    elif generate:
        st.session_state.pop("research_run", None)
        with st.spinner("Researching the selected sources…", show_time=True):
            selection = {"provider": provider, "model": model} if provider else None
            run = request("POST", "/v1/runs", {"query": query, "scope": scoped, "model": selection,
                                              "allow_hosted_upload": allow_hosted_upload})
        st.session_state["research_run"] = (edition, run)
    elif search_sources:
        st.session_state.pop(lookup_key, None)
        with st.spinner("Searching the selected sources…", show_time=True):
            lookup = request("POST", "/v1/search", {"query": query, "scope": scoped})
        st.session_state[lookup_key] = (query, edition, lookup)
    if page == "Research assistant" and (saved := st.session_state.get("research_run")):
        source_edition, run = saved
        st.caption(by_edition.get(source_edition, {}).get("title", source_edition))
        run_report(run)
    if saved_lookup := st.session_state.get(lookup_key):
        question, source_edition, lookup = saved_lookup
        st.caption(f"Search results for {question} · {by_edition.get(source_edition, {}).get('title', source_edition)}")
        for warning in lookup["warnings"]:
            st.warning(warning)
        if page == "Retrieval playground":
            st.caption("Stage times in milliseconds")
            st.json(lookup["ms"])
            columns = st.columns(4)
            for column, stage in zip(columns, ("sparse", "dense", "fused", "reranked"), strict=True):
                with column:
                    st.subheader(stage.capitalize())
                    for identifier, score in lookup["rankings"][stage][:5]:
                        item = lookup["citations"][identifier]
                        with st.expander(f"{item['provision']} · {score:.4f}"):
                            citation(item)
        else:
            for identifier in lookup["result"]:
                citation(lookup["citations"][identifier])
            if not lookup["result"]:
                st.warning("No passages matched the selected scope.")
elif page == "Saved reports":
    reports = {item["run_id"]: item for item in request("GET", "/v1/runs")}
    if not reports:
        st.info("Generated reports will appear here.")
    else:
        selected = st.selectbox("Report", list(reports), format_func=lambda identifier:
                                f"{reports[identifier]['title']} · "
                                f"{reports[identifier]['created_at'][:19].replace('T', ' ')} UTC")
        run_report(request("GET", f"/v1/runs/{selected}"))
elif page == "Document library":
    with st.form("pdf-upload", clear_on_submit=True):
        pdf = st.file_uploader("Upload PDF", type=["pdf"], help="Up to 20 MiB. Uploaded PDFs stay local.")
        upload = st.form_submit_button("Index PDF")
    if upload:
        if pdf is None:
            st.warning("Choose a PDF to index.")
        elif pdf.size > 20 * 1024 * 1024:
            st.warning("Choose a PDF no larger than 20 MiB.")
        else:
            with st.spinner("Indexing the PDF…", show_time=True):
                indexed = request("POST", f"/v1/uploads?{urlencode({'filename': pdf.name})}", content=pdf.getvalue())
            st.session_state["last_uploaded_edition"] = indexed["edition"]
            st.success(f"Indexed {indexed['title']} · {indexed['chunks']} passages. Select it in Research assistant.")
            for warning in indexed["warnings"]:
                st.warning(warning.partition(": ")[2])
    documents = request("GET", "/v1/documents")
    if documents:
        st.dataframe(documents, hide_index=True)
elif page == "Provision history":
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
        report = request("GET", f"/v1/provisions/{history['id']}?as_of={as_of.isoformat()}")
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
elif page == "Evaluation":
    runs = sorted(Path("results").glob("*/summary.json"))
    if runs:
        import pandas as pd

        selected = st.selectbox("Benchmark run", runs, format_func=lambda path: path.parent.name)
        result = json.loads(selected.read_text(encoding="utf-8"))
        questions = result.get("questions", len(result.get("case_ids", [])))
        st.caption(f"{questions} questions · snapshot {result['snapshot']}")
        metrics = result.get("metrics", result.get("metrics_at_5", {}))
        if metrics:
            st.bar_chart(pd.DataFrame.from_dict(metrics, orient="index"))
        st.json(result, expanded=False)
    else:
        st.info("No benchmark runs have been saved.")
elif page == "Fault injection lab":
    scenarios = {"Clean run": "none", "Worker timeout once": "timeout_once",
                 "Unsupported claim once": "unsupported_once",
                 "Persistent unsupported claim": "unsupported_persistent"}
    selected = st.selectbox("Scenario", list(scenarios))
    if st.button("Run scenario"):
        st.session_state["fault_run"] = request("POST", "/v1/demo/scenarios", {"fault": scenarios[selected]})
    if "fault_run" in st.session_state:
        run_report(st.session_state["fault_run"])
