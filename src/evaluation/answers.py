from time import perf_counter

from src.agents.contracts import Findings
from src.agents.reasoning import normalize
from src.agents.workflow import run_input
from src.schemas import Scope


def run_baseline(search, reasoner, query, scope, model_editions):
    start = perf_counter()
    trace = search.search(query, scope, allowed_editions=model_editions)
    passages = {}
    for key in trace["result"]:
        passage = search.snapshot.passages.get(key)
        if passage and passage.edition in model_editions and scope.allows(search.snapshot.sources[passage.edition]):
            passages[key] = passage.text

    findings, issues = [], []
    status = "abstained"
    model_calls = 0
    if passages:
        try:
            model_calls += 1
            result = Findings.model_validate(reasoner.answer(query, scope, passages))
            for finding in result.findings:
                if not finding.citations or not set(finding.citations) <= passages.keys():
                    issues.append("A draft finding used missing or ineligible citations.")
                    continue
                findings.append({"text": finding.text, "citations": [search.citation(key)
                                  for key in dict.fromkeys(finding.citations)]})
            if findings:
                status = "partial" if issues else "answered"
        except (RuntimeError, TimeoutError, ValueError) as error:
            status = "error"
            issues.append(str(error))
    else:
        issues.append("No eligible passages retrieved.")

    return {"status": status, "findings": findings, "issues": issues, "warnings": trace["warnings"],
            "retrieved_ids": list(passages), "model_calls": model_calls,
            "latency_ms": round((perf_counter() - start) * 1000, 2)}


def recovery_checks(run):
    events, report = run["events"], run["report"]
    retried = {event["task_id"] for event in events if event["node"] == "recovery"}
    injected = {event["task_id"] for event in events if event.get("injected_fault")}
    failed = {event["task_id"] for event in events
              if event["node"] == "judge" and event.get("attempt") == 1
              and event["status"] == "rejected" and "task_id" in event}
    open_tasks = {gap["task_id"] for gap in report["gaps"]}
    final_ids = {finding["claim_id"] for finding in report["findings"]}
    accepted_first = []
    retained_first = []
    if retried:
        # Finalization can merge duplicate text and preserve its citations under a different ID.
        visible = {(finding["topic"], normalize(finding["text"])):
                   {citation["evidence_id"] for citation in finding["citations"]}
                   for finding in report["findings"]}
        approved = {event["claim_id"] for event in events if event["status"] == "accepted"}
        for draft in run["history"]:
            if draft["attempt"] == 1:
                for finding in draft["findings"]:
                    claim_id = finding["claim_id"]
                    if claim_id in approved:
                        accepted_first.append(claim_id)
                        key = draft["worker"], normalize(finding["text"])
                        if set(finding["citations"]) <= visible.get(key, set()):
                            retained_first.append(claim_id)
    recovered = retried - open_tasks
    return {
        "failed_first_attempt": {"natural": sorted(failed - injected), "injected": sorted(failed & injected)},
        "retried": sorted(retried),
        "recovered": {"natural": sorted(recovered - injected), "injected": sorted(recovered & injected)},
        "recovered_with_retry_finding": sorted({claim_id.split(".")[0] for claim_id in final_ids
                                                if claim_id.split(".")[1] != "1"} & recovered),
        "injected_timeouts": sorted(injected),
        "retry_model_calls": sum(bool(event.get("model_called")) for event in events if event.get("attempt", 0) > 1),
        "first_attempt_accepted_in_retry_cases": accepted_first,
        "first_attempt_retained_in_retry_cases": retained_first,
    }


def summarize_recovery(rows):
    checks = [row["result"]["recovery"] for row in rows]
    return {
        "failed_first_attempt": {kind: sum(len(row["failed_first_attempt"][kind]) for row in checks)
                                 for kind in ("natural", "injected")},
        "recovered": {kind: sum(len(row["recovered"][kind]) for row in checks)
                      for kind in ("natural", "injected")},
        **{key: sum(len(row[key]) for row in checks) for key in
           ("retried", "recovered_with_retry_finding", "injected_timeouts",
            "first_attempt_accepted_in_retry_cases", "first_attempt_retained_in_retry_cases")},
        "retry_model_calls": sum(row["retry_model_calls"] for row in checks),
    }


def run_multi_agent(graph, query, scope):
    start = perf_counter()
    run = graph.invoke(run_input(query, scope), {"recursion_limit": 24})
    report, events = run["report"], run["events"]
    status = report["status"]
    if status == "complete":
        status = "answered"
    elif status == "abstained" and any(event.get("execution_error") for event in events):
        status = "error"
    return {"status": status, "findings": report["findings"], "issues": [gap["reason"] for gap in report["gaps"]],
            "warnings": list(dict.fromkeys(warning for event in events for warning in event.get("warnings", []))),
            "retrieved_ids": list(dict.fromkeys(key for event in events for key in event.get("evidence_ids", []))),
            "model_calls": sum(bool(event.get("model_called")) for event in events),
            "latency_ms": round((perf_counter() - start) * 1000, 2),
            "missing_facts": report["missing_facts"], "events": events, "recovery": recovery_checks(run),
            "worker_drafts": [{"task_id": draft["task_id"], "attempt": draft["attempt"], "worker": draft["worker"],
                               "findings": draft["findings"]} for draft in run.get("history", [])]}


def run_case(search, reasoner, case, model_editions, *, graph=None):
    scope = Scope.model_validate(case["scope"])
    result = (run_baseline(search, reasoner, case["query"], scope, model_editions) if graph is None
              else run_multi_agent(graph, case["query"], scope))
    cited = {(citation["edition"], span["page"]) for finding in result["findings"]
             for citation in finding["citations"] for span in citation["spans"]}
    targets = [{(item["edition"], page) for page in (item["page"], *item.get("alternate_pages", []))}
               for item in case["evidence"]]
    return {"id": case["id"], "query": case["query"], "result": result,
            "checks": {"gold_evidence_groups": len(targets),
                       "gold_evidence_groups_cited": sum(bool(cited & group) for group in targets),
                       "expected_abstention": case["expected_status"] == "abstain",
                       "abstained": result["status"] == "abstained"},
            "manual_review": {"required_findings": case["required_findings"],
                              "expected_gap": case.get("expected_gap"),
                              "gold_evidence": case["evidence"],
                              "finding_verdicts": None, "required_findings_covered": None,
                              "expected_gap_explained": None}}


def score_reviewed_answers(rows):
    verdict_counts = dict.fromkeys(("supported", "relevant", "citation_correct"), 0)
    findings = required = covered = gap_cases = explained = 0
    if not rows:
        raise ValueError("Review file is empty.")
    for row in rows:
        review = row["manual_review"]
        verdicts = review["finding_verdicts"]
        matched = review["required_findings_covered"]
        size = len(row["result"]["findings"])
        expected = len(review["required_findings"])
        if not isinstance(verdicts, list) or len(verdicts) != size:
            raise ValueError(f"{row['id']} needs a verdict for every generated finding.")
        if (not isinstance(matched, list) or any(type(index) is not int or not 1 <= index <= expected
                                                 for index in matched) or len(set(matched)) != len(matched)):
            raise ValueError(f"{row['id']} needs distinct, one-based required finding numbers.")
        for verdict in verdicts:
            if not isinstance(verdict, dict) or any(type(verdict.get(key)) is not bool for key in verdict_counts):
                raise ValueError(f"{row['id']} has a missing or invalid finding verdict flag.")
            for key in verdict_counts:
                verdict_counts[key] += verdict[key]
        if row["checks"]["expected_abstention"]:
            if type(review["expected_gap_explained"]) is not bool:
                raise ValueError(f"{row['id']} needs a judgment on its expected gap.")
            gap_cases += 1
            explained += review["expected_gap_explained"] and row["checks"]["abstained"]
        findings += size
        required += expected
        covered += len(matched)
    return {"cases": len(rows), "finding_metrics": {key: {"passed": value, "total": findings}
                                                     for key, value in verdict_counts.items()},
            "required_finding_coverage": {"passed": covered, "total": required},
            "abstentions_with_expected_gap": {"passed": explained, "total": gap_cases}}
