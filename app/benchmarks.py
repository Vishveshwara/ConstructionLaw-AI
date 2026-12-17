from collections import Counter
import json
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
METHODS = {"E1": "Keyword", "E2": "Vector", "E3": "Hybrid", "E4": "Vector + reranking",
           "E5": "Hybrid + reranking"}


def case_result(row):
    if row["expected_abstention"]:
        return "Expected abstention" if row["abstained"] else "Review"
    if row["abstained"]:
        return "Unexpected abstention"
    return {"answered": "Complete", "partial": "Partial", "error": "Failed"}.get(row["status"], row["status"])


def read_cases(directory):
    answers = directory / "answers.jsonl"
    if not answers.exists():
        return []
    cases = []
    for line in answers.read_bytes().splitlines():
        row = json.loads(line)
        result = row["result"]
        cases.append(dict(id=row["id"], question=row["query"], status=result["status"],
                          calls=result["model_calls"], seconds=round(result["latency_ms"] / 1000, 1),
                          **row["checks"]))
    return cases


def show_answers(data, cases):
    counts = Counter(case_result(row) for row in cases)
    provider = data.get("provider", "ollama")
    st.caption(f"{data['configuration']}  ·  {'OpenRouter' if provider == 'openrouter' else provider.title()}  ·  "
               f"{data['model']}  ·  {len(data['case_ids'])} cases")
    expected = data["expected_abstentions"]
    answered = len(data["case_ids"]) - expected
    columns = st.columns(4)
    columns[0].metric("Evidence cited", f"{data['gold_evidence_groups_cited']} / {data['gold_evidence_groups']}",
                      help="Required document and page groups cited at least once.")
    columns[1].metric("Complete reports", f"{counts['Complete']} / {answered}" if cases and answered else "—",
                      help="Cases expected to have an answer that finished without a reported gap.")
    columns[2].metric("Expected abstentions", f"{data['expected_abstentions_observed']} / {expected}" if expected else "—")
    duration = data.get("median_model_path_ms")
    columns[3].metric("Median time", f"{duration / 1000:.1f} s" if duration is not None else "—",
                      help="Median elapsed time for cases that called a model.")
    st.caption("These checks measure page coverage and workflow status. A complete report can still cite the wrong provision.")
    recovery = data.get("recovery")
    if recovery:
        with st.expander(f"Recovery and cost  ·  {data['model_calls']} model calls"):
            st.write(f"{recovery['recovered']['natural']} of {recovery['failed_first_attempt']['natural']} "
                     "naturally occurring task failures recovered. "
                     f"{recovery['recovered']['injected']} of {recovery['failed_first_attempt']['injected']} "
                     "injected failures recovered. "
                     f"Retries added {recovery['retry_model_calls']} calls.")
            st.write(f"In retry cases, {recovery['first_attempt_retained_in_retry_cases']} of "
                     f"{recovery['first_attempt_accepted_in_retry_cases']} accepted first-attempt findings survived.")
    if cases:
        st.subheader("Case explorer")
        choice = st.selectbox("Show cases", ["All cases", "Needs review", *sorted(counts)], label_visibility="collapsed")
        rows = []
        for row in cases:
            label = case_result(row)
            total, cited = row["gold_evidence_groups"], row["gold_evidence_groups_cited"]
            review = label not in {"Complete", "Expected abstention"} or cited < total
            if choice in {"All cases", label} or (choice == "Needs review" and review):
                rows.append({"Case": row["id"], "Status": label, "Evidence": f"{cited}/{total}" if total else "—",
                             "Time (s)": row["seconds"], "Calls": row["calls"], "Question": row["question"]})
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch", column_config={"Question": st.column_config.TextColumn(width="large")})
        else:
            st.info("No cases match this filter.")
        st.caption("Needs review includes missing evidence, incomplete reports and unexpected outcomes. Double-click a question to read it in full.")


def show_retrieval(data):
    import pandas as pd
    metrics = data.get("metrics", data.get("metrics_at_5", {}))
    st.caption(f"{data['questions']} benchmark cases  ·  Top five results  ·  Snapshot {data['snapshot']}")
    if metrics:
        scores = pd.DataFrame.from_dict(metrics, orient="index").rename(index=METHODS)
        st.subheader("How often did search find the required evidence?")
        st.bar_chart(scores["recall"].mul(100).rename("Recall (%)"), horizontal=True, color="#19735f")
        st.dataframe(scores.style.format("{:.1%}"), width="stretch")
        with st.expander("How to read the scores"):
            st.write("Recall measures how much of the required evidence appeared. Precision measures the useful "
                     "share of retrieved results. MRR rewards finding the first match early. NDCG rewards ranking "
                     "relevant results near the top. All evidence counts cases with every required source.")


def benchmarks(hosted):
    bundled = json.loads((ROOT / "data/evaluation/benchmark.json").read_bytes())
    if hosted:
        st.caption("These results come from saved local runs with hybrid search. This hosted app uses keywords and provision numbers.")
    section = st.segmented_control("Benchmark type", ["Answers", "Retrieval"], default="Answers",
                                   label_visibility="collapsed", selection_mode="single") or "Answers"
    answers = section == "Answers"
    data = bundled if answers else bundled["retrieval"]
    cases = bundled["cases"]
    if not hosted:
        pattern = "answer-eval/*/summary.json" if answers else "*/summary.json"
        runs = sorted((ROOT / "results").glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True)
        selected = st.selectbox("Benchmark run", [None, *runs], format_func=lambda path:
                                path.parent.name if path else "Published reference run", index=1 if runs else 0)
        if selected:
            try:
                data = json.loads(selected.read_bytes())
                cases = read_cases(selected.parent) if answers else []
            except (OSError, KeyError, ValueError, TypeError):
                st.warning("The selected run is incomplete. Select another saved benchmark.")
                return
    if answers:
        show_answers(data, cases)
    else:
        show_retrieval(data)
    with st.expander("Run details"):
        st.json({k: v for k, v in data.items() if k not in {"cases", "retrieval"}}, expanded=False)
    st.download_button("Download results", json.dumps(data | ({"cases": cases} if answers else {}), indent=2),
                       f"{section.lower()}-benchmark.json", "application/json", icon=":material/download:")
