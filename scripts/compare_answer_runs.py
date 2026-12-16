import argparse
import json
from pathlib import Path


MATCH_FIELDS = ("snapshot", "embedding_model", "reranker", "provider", "model", "model_digest",
                "dataset_sha256", "model_editions", "case_ids", "injected_timeout_worker")
METRICS = ("gold_evidence_groups_cited", "expected_abstentions_observed", "model_calls",
           "median_model_path_ms", "errors")


def load_run(path):
    summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
    summary.setdefault("provider", "ollama")
    summary.setdefault("injected_timeout_worker", None)
    rows = [json.loads(line) for line in (path / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
    if [row["id"] for row in rows] != summary["case_ids"]:
        raise ValueError(f"Incomplete or mismatched answer rows in {path}.")
    return summary, rows


def compare_runs(first, second):
    baseline, left = load_run(first)
    candidate, right = load_run(second)
    mismatches = [field for field in MATCH_FIELDS if baseline[field] != candidate[field]]
    if mismatches:
        raise ValueError(f"Runs cannot be paired. Different fields: {', '.join(mismatches)}.")
    changes = []
    for a, b in zip(left, right, strict=True):
        a_pages, b_pages = (row["checks"]["gold_evidence_groups_cited"] for row in (a, b))
        a_status, b_status = (row["result"]["status"] for row in (a, b))
        if (a_pages, a_status) != (b_pages, b_status):
            changes.append({"id": a["id"], "cited_groups": [a_pages, b_pages], "status": [a_status, b_status]})
    comparison = {"configurations": [baseline["configuration"], candidate["configuration"]],
            "cases": len(left), "required_evidence_groups": baseline["gold_evidence_groups"],
            "expected_abstentions": baseline["expected_abstentions"],
            "metrics": {key: [baseline[key], candidate[key]] for key in METRICS},
            "case_changes": changes, "manual_review_required": True}
    if "recovery" in candidate:
        comparison["recovery"] = {
            "baseline": baseline.get("recovery"),
            "candidate": candidate["recovery"],
            "injected_timeout_worker": candidate["injected_timeout_worker"],
            "model_call_delta": candidate["model_calls"] - baseline["model_calls"],
        }
    return comparison


def main():
    parser = argparse.ArgumentParser(description="Compare two matching answer runs in baseline-to-candidate order")
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(compare_runs(args.baseline, args.candidate), indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
