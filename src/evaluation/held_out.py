from collections import defaultdict
from datetime import date
from statistics import mean

from src.evaluation.metrics import rank_metrics
from src.retrieval.provisions import lookup_provision, read_provisions
from src.schemas import Scope


def page_key(edition, page):
    return f"{edition}#page={page}"


def page_ranking(search, ranking):
    pages = {}
    for identifier, _ in ranking:
        citation = search.citation(identifier)
        for span in citation["spans"]:
            pages[page_key(citation["edition"], span["page"])] = None
    return list(pages)


def score_pages(pages, expected, alternatives):
    matched = {}
    for page in pages:
        requirement = alternatives.get(page, page)
        if requirement in expected:
            matched.setdefault(requirement, page)
    scores = rank_metrics(pages, {matched.get(page, page): 1 for page in expected})
    return scores | {"all_evidence": float(scores["recall"] == 1)}


def check_history(snapshot, label, history, expected_pages):
    result = lookup_provision(history, date.fromisoformat(label["as_of"]), snapshot)
    version = result["version"]
    actual = result["status"]
    expected = label["expected_status"]
    row = {"id": label["id"], "track": label["track"], "expected_status": expected,
           "actual_status": actual, "as_of": label["as_of"], "expected_pages": sorted(expected_pages),
           "result": result}
    if expected != "answer":
        return row | {"passed": actual == expected and version is None}

    citations = []
    if version:
        citations = version.get("citations", [])
        if "base_citation" in version:
            citations = [version["base_citation"], version["commencement_citation"],
                         *(change["citation"] for change in version["applied_amendments"])]
    cited = {page_key(citation["edition"], citation["page"]) for citation in citations}
    effective_from = version["effective_from"] if version else None
    expected_start = label["expected_effective_from"]
    return row | {"expected_effective_from": expected_start, "actual_effective_from": effective_from,
                  "missing_pages": sorted(expected_pages - cited),
                  "passed": actual == "resolved" and effective_from == expected_start and expected_pages <= cited}


def evaluate_held_out(labels, search, experiments):
    snapshot = search.snapshot
    histories = read_provisions()
    indexed = {page_key(passage.edition, span.pdf_page)
               for passage in snapshot.passages.values() for span in passage.spans}
    rankings, dispositions = [], []
    groups = defaultdict(lambda: defaultdict(list))
    for label in labels:
        identifier, track = label["id"], label["track"]
        expected = {page_key(item["edition"], item["page"]) for item in label["evidence"]}
        if missing := expected - indexed:
            raise ValueError(f"{identifier} references pages absent from the active snapshot: {sorted(missing)}")
        if track == "provision_history":
            dispositions.append(check_history(snapshot, label, histories[label["provision_id"]], expected))
            continue

        scope = Scope.model_validate(label["scope"])
        if track == "evidence_gap":
            if scope.mode != "project_assessment" or expected or label["expected_status"] != "abstain":
                raise ValueError(f"{identifier} must be an assessment with no expected evidence")
            trace = search.search(label["query"], scope, rerank=False)
            blocked = not trace["eligible"] and not trace["result"]
            dispositions.append({"id": identifier, "track": track, "expected_status": label["expected_status"],
                                 "actual_status": "no_eligible_evidence" if blocked else "requires_answer_review",
                                 "eligible_editions": trace["eligible"], "passed": blocked,
                                 "expected_reason": label["reason"], "warnings": trace["warnings"]})
            continue

        if track not in {"cross_document", "named_source"}:
            raise ValueError(f"{identifier} has an unrecognised track: {track}")
        if scope.mode != "source_lookup" or (track == "cross_document") != (scope.edition is None):
            raise ValueError(f"{identifier} has a source edition inconsistent with its track")
        if not expected or any(not scope.allows(snapshot.sources[item["edition"]]) for item in label["evidence"]):
            raise ValueError(f"{identifier} has missing or ineligible evidence labels")
        alternatives = {page_key(item["edition"], page): page_key(item["edition"], item["page"])
                        for item in label["evidence"] for page in item.get("alternate_pages", [])}
        if missing := alternatives.keys() - indexed:
            raise ValueError(f"{identifier} references alternate pages absent from the active snapshot: {sorted(missing)}")
        trace = search.search(label["query"], scope, use_exact=False, dense_ablation=True)
        if trace["warnings"] or not trace["eligible"]:
            raise RuntimeError(f"Benchmark unavailable for {identifier}: {trace['warnings']}")
        for experiment, stage in experiments.items():
            ranking = trace["rankings"][stage]
            pages = page_ranking(search, ranking)
            scores = score_pages(pages, expected, alternatives)
            groups[track][experiment].append(scores)
            rankings.append({"id": identifier, "track": track, "experiment": experiment,
                             "scores": scores, "ranking": ranking, "top_units": pages[:5],
                             "expected_pages": sorted(expected), "alternate_pages": alternatives,
                             "shared_stage_ms": trace["ms"],
                             "truncated_pairs": trace["truncated_pairs"]})

    by_track = {track: {experiment: {metric: mean(row[metric] for row in rows) for metric in rows[0]}
                        for experiment, rows in experiments.items()} for track, experiments in groups.items()}
    checks = {}
    for track in ("provision_history", "evidence_gap"):
        rows = [row for row in dispositions if row["track"] == track]
        if rows:
            checks[track] = {"passed": sum(row["passed"] for row in rows), "total": len(rows)}
    summary = {"metrics": by_track.get("cross_document", by_track.get("named_source", {})),
               "metrics_by_track": by_track, "disposition_checks": checks,
               "summary_note": "Ranking metrics use the first five distinct edition-page citations, with MRR over "
                               "all returned pages. Evidence gaps check source eligibility. Provision history checks "
                               "status, version start and required pages. Generated answer quality is unscored."}
    return summary, rankings, dispositions
