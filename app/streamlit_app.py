from datetime import date
import json
import os
from pathlib import Path

import httpx
import streamlit as st

st.set_page_config(page_title="ConstructionLaw AI", layout="wide")
st.title("ConstructionLaw AI")
API = os.environ.get("CONSTRUCTION_API_URL", "http://127.0.0.1:8000")


def request(method, route, body=None):
    try:
        response = httpx.request(method, API + route, json=body, timeout=120)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as error:
        st.error(str(error))
        st.stop()


def citation(item):
    st.caption(f"{item['title']} · {item['provision']} · {item['edition']}")
    if item.get("reference_only"):
        st.caption("Reference edition")
    for span in item["spans"]:
        label = f"PDF page {span['page']}"
        if span["printed_page"]:
            label += f" · printed page {span['printed_page']}"
        url = span["url"]
        if item["synthetic"]:
            url = f"{API}/v1/fixture-documents/{item['edition']}#page={span['page']}"
        st.link_button(label, url)
        if span["excerpt"]:
            st.text(span["excerpt"])


def run_report(run):
    report = run["report"]
    st.subheader(report["status"].capitalize())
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
    st.dataframe([{key: event[key] for key in ("node", "task_id", "attempt", "status", "reason") if key in event}
                  for event in run["events"]], hide_index=True)


status = request("GET", "/ready")
if status["fixture"]:
    st.info("Synthetic documents and simulated model")
pages = ["Research assistant", "Document library", "Provision history", "Retrieval playground", "Evaluation"]
if status["demo_enabled"]:
    pages.append("Fault injection lab")
page = st.sidebar.radio("Workspace", pages)

if page in {"Research assistant", "Retrieval playground"}:
    query = st.text_area("Research question")
    documents = request("GET", "/v1/documents")
    editions = ["All indexed editions"] + [doc["edition"] for doc in documents]
    edition = st.selectbox("Source edition", editions)
    scoped = {"edition": None if edition == editions[0] else edition, "state": "IN-TN"}
    if st.button("Search sources", disabled=len(query.strip()) < 3):
        st.session_state["lookup"] = request("POST", "/v1/search", {"query": query, "scope": scoped})
    if page == "Research assistant" and status["generation_enabled"]:
        if status.get("model_name"):
            st.caption(f"{status['model_provider'].capitalize()} · {status['model_name']}")
        if st.button("Run agents", disabled=len(query.strip()) < 3):
            st.session_state["research_run"] = request("POST", "/v1/runs", {"query": query, "scope": scoped})
        if "research_run" in st.session_state:
            run_report(st.session_state["research_run"])
    if lookup := st.session_state.get("lookup"):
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
elif page == "Document library":
    st.dataframe(request("GET", "/v1/documents"), hide_index=True)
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
        st.caption(f"{result['questions']} questions · snapshot {result['snapshot']}")
        metrics = result.get("metrics", result.get("metrics_at_5", {}))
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
