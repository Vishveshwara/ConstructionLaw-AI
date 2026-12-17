from contextlib import closing
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
import sqlite3

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException

from scripts.fixture import fixture_sources
from scripts.pilot_backup import active_snapshot_id, restore, save
from src.agents.contracts import Finding, Findings, Plan, ReportConflict, ReportReview, Review, Task
from src.agents.reasoning import FixtureReasoner
from src.agents.workflow import build_graph, run_input
from src.api.main import create_app
from src.config import Settings
from src.evaluation.answers import run_case, run_multi_agent, score_reviewed_answers
from src.evaluation.held_out import evaluate_held_out, score_pages
from src.evaluation.metrics import rank_metrics
from src.ingestion.legal_chunker import chunk_pages
from src.ingestion.pdf_parser import Page, parse_pdf
from src.retrieval.hybrid import Search, reciprocal_rank_fusion
from src.retrieval.index import Index
from src.retrieval.models import FixtureEncoder
from src.runtime import open_index
from src.schemas import Scope


@pytest.fixture
def corpus(tmp_path):
    root = tmp_path / "raw"
    sources = fixture_sources(root)
    encoder = FixtureEncoder()
    index = Index(tmp_path / "data", QdrantClient(":memory:"))
    snapshot = index.build(sources, root, encoder)
    yield index, snapshot, root, sources, encoder
    index.client.close()


def test_idempotent_snapshot_citations_and_failed_publish(corpus):
    index, snapshot, root, sources, encoder = corpus
    repeat = index.build(sources, root, encoder)
    assert repeat.id == snapshot.id
    assert set(repeat.passages) == set(snapshot.passages)
    assert index.client.count(snapshot.collection, exact=True).count == 3

    search = Search(snapshot, index.client, encoder)
    result = search.search("Rule 4 written planning permission", Scope(edition="demo-building"))
    citation = search.citation(result["result"][0])
    assert citation["edition"] == "demo-building"
    assert citation["provision"] == "Rule 4"
    assert citation["spans"][0]["page"] == 1

    with pytest.raises(ValueError, match="SHA-256"):
        index.build([sources[0].model_copy(update={"sha256": "0" * 64})], root, encoder)
    assert index.active().id == snapshot.id


def test_add_source_reuses_only_compatible_embeddings(corpus, monkeypatch):
    index, snapshot, root, sources, encoder = corpus
    encoded = []
    original_encode = encoder.encode

    def track(texts, **kwargs):
        encoded.extend(texts)
        return original_encode(texts, **kwargs)

    monkeypatch.setattr(encoder, "encode", track)
    added = sources[0].model_copy(update={"edition": "new-edition"})
    refreshed = index.build([*sources, added], root, encoder)
    assert len(encoded) == 1
    assert list(refreshed.passages)[:len(snapshot.passages)] == list(snapshot.passages)
    assert index.client.count(refreshed.collection, exact=True).count == 4

    encoded.clear()
    index.build([*sources, added], root, encoder, strategy="fixed")
    assert len(encoded) == 4


def test_scope_is_applied_to_both_indexes(corpus):
    index, _, root, sources, encoder = corpus
    active = sources[0].model_copy(update={"demo_only": False, "review_status": "verified",
                                          "effective_from": date(2020, 1, 1),
                                          "reviewed_through": date(2026, 12, 14)})
    old = active.model_copy(update={"edition": "old", "effective_from": date(2015, 1, 1),
                                    "effective_to": date(2020, 1, 1)})
    other_state = active.model_copy(update={"edition": "other-state", "state": "IN-KA"})
    snapshot = index.build([active, old, other_state, *sources[1:]], root, encoder)
    search = Search(snapshot, index.client, encoder)
    assert not search.search("Planning permission", Scope(mode="project_assessment", state="IN-TN",
                                                            as_of=date(2026, 12, 15)))["result"]
    trace = search.search("Planning permission", Scope(mode="project_assessment", state="IN-TN",
                                                       as_of=date(2021, 1, 1)))
    assert trace["eligible"] == ("demo-building",)
    for stage in ("dense", "sparse"):
        assert [search.snapshot.passages[key].edition for key, _ in trace["rankings"][stage]] == ["demo-building"]


def test_chunkers_keep_page_offsets_and_progress(corpus):
    _, _, _, sources, encoder = corpus
    pages = [Page(1, "6", "Rule 4 - Written permission\n\n" + "a paragraph " * 130),
             Page(2, "7", "(2) Preserve the exception.\nRule 5 - Authority\n\nText.")]
    originals = {page.number: page.text for page in pages}
    for strategy in ("legal", "fixed", "recursive"):
        chunks = chunk_pages(sources[0], "digest", pages, encoder.count, strategy, budget=70, overlap=10)
        assert len(chunks) < 50
        assert any("Preserve the exception" in c.text for c in chunks)
        for chunk in chunks:
            assert encoder.count(chunk.search_text) <= 70
            for span in chunk.spans:
                assert span.text == originals[span.pdf_page][span.start:span.end]
        if strategy == "legal":
            assert any(c.provision == "Rule 4" and "Preserve the exception" in c.text for c in chunks)


def test_scan_warns_without_indexing_unreviewed_ocr(tmp_path):
    target = tmp_path / "scan.pdf"
    with pymupdf.open() as original, pymupdf.open() as scanned:
        raster_page = original.new_page(width=300, height=100)
        raster_page.insert_text((15, 30), "Rule 17 scanned threshold 2.5 metres")
        image = raster_page.get_pixmap()
        scanned.new_page(width=300, height=100).insert_image((0, 0, 300, 100), pixmap=image)
        scanned.save(target)
    pages, warnings = parse_pdf(target)
    assert pages == []
    assert any("PDF page 1: OCR" in warning for warning in warnings)


def test_central_gazette_marginal_titles_do_not_interrupt_quotations(tmp_path):
    path = tmp_path / "gazette.pdf"
    with pymupdf.open() as document:
        page = document.new_page(width=612, height=792)
        page.insert_text((65, 90), "Filing of\ncomplaints", fontsize=9)
        page.insert_text((125, 90), "31. (1) Any person may file a complaint with the\nAuthority.", fontsize=9)
        page.insert_text((500, 90), "Cross note", fontsize=9)
        document.save(path)
    pages, _ = parse_pdf(path, layout="central_gazette_act")
    assert " ".join(pages[0].text.split()) == "31. (1) Any person may file a complaint with the Authority."
    unscoped, _ = parse_pdf(path)
    assert "complaints" in unscoped[0].text and "Cross note" in unscoped[0].text


def test_gazette_section_margins_and_annexure_namespaces(corpus):
    _, _, _, sources, encoder = corpus
    act = sources[1].model_copy(update={"instrument": "act"})
    pages = [Page(1, None, "1. (1) This Act begins here.\nDefinitions.        2. In this Act, terms follow.\n")]
    provisions = chunk_pages(act, "digest", pages, encoder.count)
    assert [p.provision for p in provisions] == ["Section 1", "Section 2"]

    pages = [Page(1, None, "Rule 4 - Planning permits\nThe primary rule.\n"),
             Page(2, None, "Annexure - II\n4. Other matter.— Ancillary provision.\n")]
    provisions = chunk_pages(sources[0], "digest", pages, encoder.count)
    assert provisions[0].provision == "Rule 4"
    assert provisions[-1].provision == "Annexure - II / Rule 4"


def test_numbered_regulations_and_model_clauses(corpus):
    _, _, _, sources, encoder = corpus
    regulations = sources[0].model_copy(update={"instrument": "regulations", "layout": "numbered"})
    pages = [
        Page(1, None, "Contents\nAnnexures\n"),
        Page(2, None, "1. Short title:\nText.\n2. (1) Definitions.\nText.\n"),
        Page(3, None, "Annexure - I\n3. Example entry.\n"),
    ]
    assert [p.provision for p in chunk_pages(regulations, "digest", pages, encoder.count)] == [
        "Preamble", "Regulation 1", "Regulation 2", "Annexure - I",
    ]
    model = regulations.model_copy(update={"layout": "decimal"})
    pages = [Page(1, None, "5.4.3 Stairways ................ 84\n"),
             Page(2, None, "5.4.3 Stairways\nProvision text.\n")]
    assert [p.provision for p in chunk_pages(model, "digest", pages, encoder.count)] == [
        "Preamble", "Clause 5.4.3",
    ]


def test_requested_remedy_is_found_alongside_exact_section(corpus):
    index, snapshot, _, _, encoder = corpus
    source = snapshot.sources["demo-building"].model_copy(update={"instrument": "act"})
    pages = [Page(1, None, "Section 49\nPlanning decisions.\nSection 50\nOrders under section 49.\n"
                           "Section 79\nAppeal against a decision under section 49.\n")]
    passages = chunk_pages(source, "digest", pages, encoder.count)
    local = replace(snapshot, passages={p.id: p for p in passages})
    search = Search(local, index.client, encoder)
    result = search.search("Time to appeal a decision under section 49?", Scope(edition=source.edition))
    assert result["result"][:2] == [passages[0].id, passages[2].id]


def test_compiled_act_sections_remain_separately_searchable(corpus):
    index, _, root, sources, encoder = corpus
    path = root / "compiled-act.pdf"
    with pymupdf.open() as document:
        document.new_page().insert_text(
            (50, 50), "1. Short title.\n2. general definitions.\n2-A. Inserted delegation provision.\n3. Next section.",
        )
        document.save(path)
    source = sources[0].model_copy(update={"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
                                          "instrument": "act", "layout": "compiled_act"})
    snapshot = index.build([source], root, encoder)
    assert [p.provision for p in snapshot.passages.values()] == [
        "Section 1", "Section 2", "Section 2-A", "Section 3",
    ]
    search = Search(snapshot, index.client, encoder)
    result = search.search("Show Section 2 – A", Scope(edition=source.edition))
    assert [snapshot.passages[key].provision for key, _ in result["rankings"]["exact"]] == ["Section 2-A"]


def test_gazette_page_range_preserves_original_citation_page(corpus):
    index, _, root, sources, encoder = corpus
    path = root / "gazette.pdf"
    with pymupdf.open() as document:
        for body in ("Contents and unrelated notices", "The selected planning amendment",
                     "A separate act about another subject"):
            document.new_page().insert_text((50, 50), body)
        document.save(path)
    source = sources[0].model_copy(update={"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest(),
                                          "target_provision": "Planning amendment", "pdf_pages": (2, 2)})
    snapshot = index.build([source], root, encoder)
    passage, = snapshot.passages.values()
    assert passage.text.strip() == "The selected planning amendment"
    assert passage.spans[0].pdf_page == 2
    search = Search(snapshot, index.client, encoder)
    assert search.citation(passage.id)["spans"][0]["url"].endswith("#page=2")
    with pytest.raises(ValueError, match="Page range"):
        parse_pdf(path, (2, 4))


def test_reference_editions_require_explicit_lookup(corpus):
    _, _, _, sources, _ = corpus
    source = sources[0].model_copy(update={"reference_only": True, "demo_only": False,
                                          "review_status": "verified", "effective_from": date(2020, 1, 1),
                                          "reviewed_through": date(2026, 12, 15)})
    assert not Scope(state="IN-TN").allows(source)
    assert Scope(edition=source.edition).allows(source)
    assessment = Scope(mode="project_assessment", state="IN-TN", edition=source.edition, as_of=date(2026, 12, 15))
    assert not assessment.allows(source)


def test_dense_failure_falls_back_to_scoped_keyword_search(corpus, monkeypatch):
    index, snapshot, _, _, encoder = corpus

    def unavailable(*args, **kwargs):
        raise ResponseHandlingException(RuntimeError("fixture connection unavailable"))

    monkeypatch.setattr(index.client, "query_points", unavailable)
    search = Search(snapshot, index.client, encoder)
    result = search.search("Written planning permission", Scope(edition="demo-building"))
    assert result["warnings"]
    assert len(result["result"]) == 1
    assert search.citation(result["result"][0])["edition"] == "demo-building"


def test_missing_embedded_collection_falls_back_to_keywords(corpus):
    index, snapshot, _, _, encoder = corpus
    search = Search(replace(snapshot, id="missing"), index.client, encoder)
    result = search.search("Written planning permission", Scope(edition="demo-building"))
    assert result["warnings"] == ["Dense search collection is missing. Used scoped keyword search."]
    assert len(result["result"]) == 1
    assert search.citation(result["result"][0])["edition"] == "demo-building"


def test_rank_metrics_and_fusion():
    score = rank_metrics(["a", "x", "a", "b", "y", "c"], dict.fromkeys("abcd", 1))
    assert score == pytest.approx({"precision": 0.6, "recall": 0.75, "mrr": 1, "ndcg": 0.73659})
    assert reciprocal_rank_fusion(["a", "a", "b"], ["b", "a"]) == [
        ("a", pytest.approx(1 / 61 + 1 / 62)),
        ("b", pytest.approx(1 / 62 + 1 / 61)),
    ]


def test_held_out_evaluation_scores_cross_document_pages_and_checks_scope(corpus):
    index, snapshot, _, _, encoder = corpus
    search = Search(snapshot, index.client, encoder)
    labels = [
        {"id": "multi", "track": "cross_document", "query": "planning permission and apartment registration",
         "scope": {"state": "IN-TN"}, "evidence": [{"edition": "demo-building", "page": 1},
                                                   {"edition": "demo-legal", "page": 1}]},
        {"id": "gap", "track": "evidence_gap", "query": "planning permission", "evidence": [],
         "scope": {"state": "IN-TN", "mode": "project_assessment", "as_of": "2026-12-15"},
         "expected_status": "abstain", "reason": "missing_reviewed_sources"},
    ]
    summary, rankings, dispositions = evaluate_held_out(labels, search, {"E3": "fused"})
    assert rankings[0]["scores"]["recall"] == rankings[0]["scores"]["all_evidence"] == 1
    assert {"demo-building#page=1", "demo-legal#page=1"} <= set(rankings[0]["top_units"])
    assert dispositions[0]["actual_status"] == "no_eligible_evidence"
    assert summary["disposition_checks"]["evidence_gap"] == {"passed": 1, "total": 1}


def test_answer_baseline_uses_one_model_call_and_keeps_only_retrieved_citations(corpus):
    index, snapshot, _, _, encoder = corpus
    search = Search(snapshot, index.client, encoder)
    calls = []

    class AnswerReasoner:
        def answer(self, question, scope, passages):
            calls.append((question, set(passages)))
            evidence_id, = passages
            return Findings(findings=[Finding(text="One supported draft", citations=[evidence_id]),
                                      Finding(text="Invalid citation", citations=["unretrieved"])])

    case = {"id": "test", "query": "What registration is required?", "scope": {"state": "IN-TN"},
            "expected_status": "answer", "required_findings": ["Expected text"],
            "evidence": [{"edition": "demo-legal", "page": 1}]}
    row = run_case(search, AnswerReasoner(), case, frozenset({"demo-legal"}))
    assert len(calls) == row["result"]["model_calls"] == 1
    assert row["result"]["status"] == "partial"
    assert [f["text"] for f in row["result"]["findings"]] == ["One supported draft"]
    assert row["checks"]["gold_evidence_groups_cited"] == 1
    assert row["manual_review"]["finding_verdicts"] is None
    blocked = dict(case, scope={"state": "IN-KA"}, expected_status="abstain", evidence=[])
    row = run_case(search, AnswerReasoner(), blocked, frozenset({"demo-legal"}))
    assert len(calls) == 1 and row["result"]["model_calls"] == 0
    assert row["checks"]["abstained"]


def test_a2_routes_worker_findings_without_judge_or_retries(corpus):
    index, snapshot, _, _, encoder = corpus

    class UnreviewedReasoner(FixtureReasoner):
        def find(self, question, task, passages, feedback):
            result = super().find(question, task, passages, feedback)
            if task.worker == "legal":
                result.findings.append(Finding(text="Invalid citation", citations=["unretrieved"]))
            return result

        def judge(self, *args):
            raise AssertionError("A2 must bypass claim review")

        def review_report(self, *args):
            raise AssertionError("A2 must bypass report review")

    graph = build_graph(Search(snapshot, index.client, encoder), UnreviewedReasoner(),
                        fixture=True, review_enabled=False)
    question = "What permits, registration and fire safety review are needed?"
    result = run_multi_agent(graph, question, Scope(state="IN-TN"))
    assert result["status"] == "partial" and len(result["findings"]) == 3
    assert result["model_calls"] == 4
    assert result["issues"] == ["A draft finding used missing or ineligible citations."]
    assert {event["attempt"] for event in result["events"] if "attempt" in event} == {1}
    assert not {event["node"] for event in result["events"]} & {"judge", "recovery", "report_review"}
    assert run_multi_agent(graph, question, Scope(state="IN-KA"))["model_calls"] == 0


def test_a3_reviews_findings_and_report_without_retrying(corpus):
    index, snapshot, _, _, encoder = corpus

    class ReviewingReasoner(FixtureReasoner):
        def find(self, question, task, passages, feedback):
            result = super().find(question, task, passages, feedback)
            result.findings.append(Finding(text="Unsupported trial claim", citations=list(passages)))
            return result

    graph = build_graph(Search(snapshot, index.client, encoder), ReviewingReasoner(),
                        fixture=True, retries_enabled=False)
    result = run_multi_agent(graph, "When is registration needed?", Scope(edition="demo-legal"))
    assert result["status"] == "partial" and len(result["findings"]) == 1
    assert result["model_calls"] == 4
    assert result["issues"] == ["Claim is absent from cited evidence"]
    assert {event["attempt"] for event in result["events"] if "attempt" in event} == {1}
    assert any(event["node"] == "report_review" for event in result["events"])
    assert not any(event["node"] == "recovery" for event in result["events"])


def test_a4_benchmark_counts_targeted_retry_and_preserved_findings(corpus):
    index, snapshot, _, _, encoder = corpus
    search = Search(snapshot, index.client, encoder)
    question = "What permits, registration and fire safety review are needed?"
    scope = Scope(state="IN-TN")
    runs = [
        run_multi_agent(build_graph(search, FixtureReasoner(), fixture=True, retries_enabled=retries_enabled,
                                    benchmark_timeout_worker="legal"), question, scope)
        for retries_enabled in (False, True)
    ]
    baseline, candidate = runs
    assert baseline["status"] == "partial" and candidate["status"] == "answered"
    assert candidate["model_calls"] - baseline["model_calls"] == 2
    checks = candidate["recovery"]
    assert checks["failed_first_attempt"] == {"natural": [], "injected": ["T2"]}
    assert checks["retried"] == checks["recovered"]["injected"] == checks["recovered_with_retry_finding"] == ["T2"]
    assert checks["recovered"]["natural"] == []
    assert checks["retry_model_calls"] == 2
    assert checks["first_attempt_accepted_in_retry_cases"] == checks["first_attempt_retained_in_retry_cases"]
    assert len(checks["first_attempt_retained_in_retry_cases"]) == 2
    assert [draft["task_id"] for draft in candidate["worker_drafts"] if draft["attempt"] > 1] == ["T2"]


def test_answer_scoring_requires_complete_human_labels():
    row = {"id": "AN-example", "result": {"findings": [{"text": "Finding"}]},
           "checks": {"expected_abstention": False},
           "manual_review": {"required_findings": ["A", "B"], "required_findings_covered": [2],
                             "finding_verdicts": [{"supported": True, "relevant": True, "citation_correct": False}]}}
    scores = score_reviewed_answers([row])
    assert scores["finding_metrics"]["citation_correct"] == {"passed": 0, "total": 1}
    assert scores["required_finding_coverage"] == {"passed": 1, "total": 2}
    row["manual_review"]["finding_verdicts"] = None
    with pytest.raises(ValueError, match="verdict for every generated finding"):
        score_reviewed_answers([row])


def test_held_out_evaluation_counts_alternate_citations_once():
    expected = {"a#page=3", "b#page=5"}
    aliases = {"a#page=9": "a#page=3"}
    scores = score_pages(["a#page=9", "a#page=3"], expected, aliases)
    assert scores["recall"] == 0.5 and scores["all_evidence"] == 0
    scores = score_pages(["a#page=9", "b#page=5"], expected, aliases)
    assert scores["recall"] == scores["all_evidence"] == 1


def test_local_model_source_allowlist_applies_to_planning_and_workers(corpus):
    index, snapshot, _, _, encoder = corpus
    for edition, source in snapshot.sources.items():
        snapshot.sources[edition] = source.model_copy(update={"demo_only": False})
    search = Search(snapshot, index.client, encoder)
    question = "What apartment registration is needed?"
    scope = Scope(state="IN-TN")

    approved = build_graph(search, FixtureReasoner(), model_source_editions={"demo-legal"})
    result = approved.invoke(run_input(question, scope))["report"]
    assert result["status"] == "complete"
    assert {citation["edition"] for finding in result["findings"] for citation in finding["citations"]} == {"demo-legal"}

    restricted = build_graph(search, FixtureReasoner())
    assert restricted.invoke(run_input(question, scope))["report"]["status"] == "abstained"
    other_edition = Scope(state="IN-TN", edition="demo-building")
    assert approved.invoke(run_input(question, other_edition))["report"]["status"] == "abstained"


def test_planner_dispatches_one_eligible_worker_per_domain(corpus, monkeypatch):
    index, snapshot, _, _, encoder = corpus
    reasoner = FixtureReasoner()

    def overlapping_plan(question, scope, *, workers):
        assert set(workers) == {"legal"}
        return Plan(tasks=[Task(worker="legal", query="Find registration"),
                           Task(worker="legal", query="Find registration requirements"),
                           Task(worker="building", query="Find planning permission")])

    monkeypatch.setattr(reasoner, "plan", overlapping_plan)
    graph = build_graph(Search(snapshot, index.client, encoder), reasoner, fixture=True)
    result = graph.invoke(run_input("Find registration", Scope(edition="demo-legal")))
    assert [task["worker"] for task in result["plan"]] == ["legal"]
    assert result["report"]["status"] == "complete"


@pytest.mark.parametrize(("scenario", "status", "attempts"), [
    ("exclude", "complete", 1), ("exclude_all", "abstained", 1), ("recover", "complete", 2),
    ("uncited", "complete", 2), ("exhaust", "partial", 3),
])
def test_claim_review_retains_supported_findings_and_excludes_irrelevant_ones(corpus, scenario, status, attempts):
    index, snapshot, _, _, encoder = corpus
    relevant = "The developer registers apartment projects"
    irrelevant = "fictional estates office"
    unsupported = "Registration is due 90 days after advertising."
    correction = "before advertising"
    feedback_seen = []

    class MixedReasoner(FixtureReasoner):
        def find(self, question, task, passages, feedback):
            feedback_seen.append(feedback)
            if not feedback:
                texts = [irrelevant] if scenario == "exclude_all" else [relevant, irrelevant]
                if scenario in {"recover", "uncited", "exhaust"}:
                    texts.append(unsupported)
            else:
                texts = [correction] if scenario != "exhaust" else [relevant]
            findings = [Finding(text=text, citations=list(passages)) for text in texts]
            if scenario == "uncited" and not feedback:
                findings[-1].citations = []
            return Findings(findings=findings)

        def judge(self, question, results):
            review = super().judge(question, results)
            excluded_id = next((finding["claim_id"] for finding in results[0]["findings"]
                                if finding["text"] == irrelevant), None)
            for decision in review.decisions:
                if decision.claim_id == excluded_id:
                    assert decision.evidence_supported
                    decision.relevant_to_question = False
                    decision.reason = "The question asks what and when, without asking which office."
            return review

    graph = build_graph(Search(snapshot, index.client, encoder), MixedReasoner(), fixture=True)
    result = graph.invoke(run_input("What registration is required and when?", Scope(edition="demo-legal")))
    report = result["report"]
    assert report["status"] == status
    expected = {"exclude": [relevant], "exclude_all": [], "recover": [relevant, correction],
                "uncited": [relevant, correction], "exhaust": [relevant]}
    assert [finding["text"] for finding in report["findings"]] == expected[scenario]
    assert len(feedback_seen) == attempts
    assert all(unsupported in message and irrelevant not in message for message in feedback_seen[1:])
    excluded, = [event for event in result["events"] if event["status"] == "excluded"]
    assert excluded["claim_id"] == ("T1.1.1" if scenario == "exclude_all" else "T1.1.2")
    assert excluded["evidence_supported"] is True and excluded["relevant_to_question"] is False
    if scenario == "uncited":
        assert next(event for event in result["events"] if event.get("claim_id") == "T1.1.3")["reason"] == "Finding has no citation"


@pytest.mark.parametrize("ineligible", [{"state": "IN-KA"}, {"effective_from": date(2026, 1, 1)}])
def test_finding_with_ineligible_citation_cannot_reach_the_judge(corpus, monkeypatch, ineligible):
    index, snapshot, _, _, encoder = corpus
    good = {"demo_only": False, "allow_model": True, "review_status": "verified", "domain": "legal",
            "effective_from": date(2024, 1, 1), "reviewed_through": date(2026, 12, 15)}
    snapshot.sources["demo-legal"] = snapshot.sources["demo-legal"].model_copy(update=good)
    snapshot.sources["demo-building"] = snapshot.sources["demo-building"].model_copy(update=good | ineligible)
    wrong = next(key for key, passage in snapshot.passages.items() if passage.edition == "demo-building")
    search = Search(snapshot, index.client, encoder)
    retrieve = search.search

    def return_extra_passage(*args, **kwargs):
        trace = retrieve(*args, **kwargs)
        return trace | {"result": trace["result"] + [wrong]}

    monkeypatch.setattr(search, "search", return_extra_passage)

    class WrongCitationReasoner(FixtureReasoner):
        def find(self, question, task, passages, feedback):
            assert wrong not in passages
            relevant = super().find(question, task, passages, feedback)
            return Findings(findings=[*relevant.findings, Finding(text="Ineligible evidence", citations=[wrong])])

        def judge(self, question, results):
            assert all(wrong not in finding["citations"] for result in results for finding in result["findings"])
            return super().judge(question, results)

    graph = build_graph(search, WrongCitationReasoner())
    scope = Scope(mode="project_assessment", state="IN-TN", as_of=date(2025, 1, 1))
    report = graph.invoke(run_input("When is registration needed?", scope))["report"]
    assert report["status"] == "partial"
    assert [citation["edition"] for finding in report["findings"] for citation in finding["citations"]] == ["demo-legal"]
    assert report["gaps"][0]["reason"] == "Citation is outside the retrieved evidence"


@pytest.mark.parametrize("fault", ["timeout", "malformed", "empty", "missing", "duplicate", "unknown"])
def test_claim_review_leaves_unverified_findings_out_of_report(corpus, fault):
    index, snapshot, _, _, encoder = corpus

    class UnreliableJudge(FixtureReasoner):
        def find(self, question, task, passages, feedback):
            return Findings(findings=[Finding(text=text, citations=list(passages))
                                      for text in ("registers apartment projects", "before advertising")])

        def judge(self, question, results):
            if fault == "timeout":
                raise TimeoutError("Judge timed out")
            if fault == "malformed":
                return {"decisions": [{"claim_id": "T1.1.1"}]}
            if fault == "empty":
                return None
            decisions = super().judge(question, results).decisions
            if fault == "missing":
                return Review(decisions=decisions[:1])
            if fault == "duplicate":
                return Review(decisions=[*decisions, decisions[0]])
            return Review(decisions=[*decisions, decisions[0].model_copy(update={"claim_id": "unexpected"})])

    graph = build_graph(Search(snapshot, index.client, encoder), UnreliableJudge(), fixture=True)
    result = graph.invoke(run_input("What registration is required and when?", Scope(edition="demo-legal")))
    report = result["report"]
    assert len([event for event in result["events"] if event["node"] == "recovery"]) == 2
    assert report["gaps"]
    if fault == "missing":
        assert report["status"] == "partial"
        assert [finding["text"] for finding in report["findings"]] == ["registers apartment projects"]
    else:
        assert report["status"] == "failed"
        assert report["findings"] == []


@pytest.mark.parametrize("outcome", ["conflict", "all_conflict", "coverage", "timeout", "unknown_id", "malformed"])
def test_report_review_withholds_conflicts_and_marks_unresolved_coverage(corpus, outcome):
    index, snapshot, _, _, encoder = corpus

    class ReportReasoner(FixtureReasoner):
        def review_report(self, question, scope, findings, gaps, missing_facts):
            assert scope["state"] == "IN-TN"
            assert all(finding["sources"] for finding in findings)
            first, second, third = [finding["claim_id"] for finding in findings]
            if outcome == "timeout":
                raise TimeoutError("Review timed out")
            if outcome == "malformed":
                return {"conflicts": []}
            if outcome == "coverage":
                return ReportReview(conflicts=[], unanswered_parts=["The application route is still open."],
                                    missing_facts=["Local authority area"])
            conflicts = [ReportConflict(claim_ids=(first, "unknown" if outcome == "unknown_id" else second),
                                        reason="The test review flags a conflict.")]
            if outcome == "all_conflict":
                conflicts.append(ReportConflict(claim_ids=(second, third), reason="Another conflict."))
            return ReportReview(conflicts=conflicts, unanswered_parts=[], missing_facts=[])

    graph = build_graph(Search(snapshot, index.client, encoder), ReportReasoner(), fixture=True)
    result = graph.invoke(run_input("Which permits, registration and fire safety rules apply?", Scope(state="IN-TN")))
    report = result["report"]
    assert report["status"] == ("abstained" if outcome == "all_conflict" else "partial")
    assert len(report["findings"]) == {"conflict": 1, "all_conflict": 0}.get(outcome, 3)
    assert report["gaps"]
    event, = [event for event in result["events"] if event["node"] == "report_review"]
    assert event["status"] == ("failed" if outcome in {"timeout", "unknown_id", "malformed"} else "issues_found")
    if outcome in {"conflict", "all_conflict"}:
        assert not set(event["withheld_claim_ids"]) & {finding["claim_id"] for finding in report["findings"]}
    if outcome == "coverage":
        assert report["missing_facts"] == ["Local authority area"]
        assert any(gap["topic"] == "unanswered question" for gap in report["gaps"])
    assert not any(event["node"] == "recovery" for event in result["events"])


@pytest.mark.parametrize(("fault", "expected", "safety_attempts"), [
    ("none", "complete", 1),
    ("timeout_once", "complete", 2),
    ("unsupported_once", "complete", 2),
    ("unsupported_persistent", "partial", 3),
])
def test_graph_with_recovery(corpus, fault, expected, safety_attempts):
    index, snapshot, _, _, encoder = corpus
    graph = build_graph(Search(snapshot, index.client, encoder), FixtureReasoner(),
                        fixture=True, checkpointer=InMemorySaver(), allow_faults=True)
    question = "Which permits, registration and fire safety rules apply?"
    state = graph.invoke(run_input(question, Scope(state="IN-TN"), fault),
                         {"configurable": {"thread_id": fault}, "recursion_limit": 24})
    assert state["report"]["status"] == expected
    assert len([event for event in state["events"] if event["node"] == "building"]) == 1
    assert len([event for event in state["events"] if event["node"] == "legal"]) == 1
    assert len([event for event in state["events"] if event["node"] == "safety"]) == safety_attempts
    assert len([event for event in state["events"] if event["node"] == "synthesis"]) == safety_attempts
    assert "No fire safety review is required" not in str(state["report"])


def test_graph_abstains_and_fault_route_is_isolated(tmp_path):
    settings = Settings(data_dir=tmp_path / "processed", qdrant_url="")
    index = open_index(settings)
    root = settings.data_dir / "fixtures"
    index.build(fixture_sources(root), root, FixtureEncoder())
    index.client.close()
    with TestClient(create_app(settings)) as client:
        assert client.get("/ready").json()["fixture"]
        result = client.post("/v1/search", json={"query": "Rule 4", "scope": {"edition": "demo-building"}})
        assert result.status_code == 200
        citation_id = result.json()["result"][0]
        assert client.get(f"/v1/evidence/{citation_id}").json()["provision"] == "Rule 4"
        assert client.get("/v1/fixture-documents/demo-building").content.startswith(b"%PDF-")
        assert client.post("/v1/demo/scenarios", json={"fault": "unsupported_once"}).status_code == 404
        unavailable = client.post("/v1/runs", json={"query": "Which permit is needed?", "scope": {"state": "IN-KA"}})
        assert unavailable.json()["report"]["status"] == "abstained"

    demo = settings.model_copy(update={"app_env": "demo", "fault_lab_enabled": True})
    with TestClient(create_app(demo)) as client:
        result = client.post("/v1/demo/scenarios", json={"fault": "unsupported_persistent"})
        assert result.status_code == 200
        assert result.json()["report"]["status"] == "partial"
        saved = client.get(f"/v1/runs/{result.json()['run_id']}")
        assert saved.json() == result.json()


def test_streamlit_reopens_research_report_in_new_session(tmp_path, monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    app_path = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"
    settings = Settings(data_dir=tmp_path / "processed", qdrant_url="")
    index = open_index(settings)
    root = settings.data_dir / "fixtures"
    index.build(fixture_sources(root), root, FixtureEncoder())
    index.client.close()

    with TestClient(create_app(settings)) as client:
        def request(method, url, *, json, content, timeout):
            return client.request(method, url, json=json, content=content)

        monkeypatch.setattr("httpx.request", request)
        app = app_test.from_file(app_path).run()
        app.button[0].click().run()
        assert any("at least three characters" in item.value for item in app.warning)
        app.text_area[0].set_value("What permit is required?")
        app.selectbox[0].select("demo-building")
        app.button[0].click().run()
        assert not app.exception
        assert app.subheader[0].value == "Complete"
        assert app.header[0].value == "What permit is required"
        assert any("Generated in" in caption.value for caption in app.caption)
        assert app.get("link_button")[0].proto.url.endswith("/demo-building#page=1")

        reopened = app_test.from_file(app_path).run()
        reopened.sidebar.radio[0].set_value("Saved reports").run()
        assert not reopened.exception
        assert reopened.subheader[0].value == "Complete"
        assert reopened.header[0].value == "What permit is required"
        assert reopened.get("link_button")[0].proto.url.endswith("/demo-building#page=1")
        reopened.text_input[0].set_value("unknown heading").run()
        assert any("No matching reports" in item.value for item in reopened.info)
        reopened.text_input[0].set_value("PERMIT").run()
        assert reopened.header[0].value == "What permit is required"

        app.text_area[0].set_value("What is the color of the moon?")
        app.button[0].click().run()
        assert not app.exception
        assert app.subheader[0].value == "Abstained"
        assert any("No supported research task" in item.value for item in app.warning)


def test_uploaded_pdf_is_searchable_and_hosted_models_require_opt_in(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_dir=tmp_path / "processed", qdrant_url="",
                        llm_provider="ollama", llm_model="local:test",
                        openrouter_api_key="openrouter-test", groq_api_key="groq-test")
    root = tmp_path / "official"
    encoder = FixtureEncoder()
    encoder.identity = "test-encoder"
    sources = [source.model_copy(update={"demo_only": False, "allow_model": True})
               for source in fixture_sources(root)]
    index = open_index(settings)
    original = index.build(sources, root, encoder)
    index.client.close()
    monkeypatch.setattr("src.api.main.open_search",
                        lambda index, settings, fixture: Search(index.active(), index.client, encoder))
    monkeypatch.setattr("src.api.main.httpx.get", lambda *args, **kwargs: httpx.Response(
        200, json={"models": [{"name": "local:test", "size": 100},
                              {"name": "cloud:test", "size": 100, "remote_host": "ollama.com"}]},
        request=httpx.Request("GET", "http://127.0.0.1:11434/api/tags"),
    ))
    providers = []

    def reasoner(config, *, fixture):
        providers.append((config.llm_provider, config.llm_model))
        return FixtureReasoner()

    monkeypatch.setattr("src.api.main.create_reasoner", reasoner)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 50), "The fictional registration deposit is seventy-three rupees.")
        content = pdf.tobytes()

    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/models").json() == {"ollama": ["local:test"], "openrouter": [], "groq": []}
        upload = client.post("/v1/uploads", params={"filename": "Tender terms.pdf"}, content=content)
        assert upload.status_code == 200
        edition = upload.json()["edition"]
        assert upload.json()["chunks"] == 1
        updated = client.get("/ready").json()["snapshot"]
        assert updated != original.id
        assert client.post("/v1/uploads", params={"filename": "Duplicate.pdf"}, content=content).json()["edition"] == edition
        assert client.get("/ready").json()["snapshot"] == updated
        assert client.get(f"/v1/uploaded-documents/{edition}").content == content
        assert client.post("/v1/uploads", params={"filename": "broken.pdf"}, content=b"%PDF-broken").status_code == 422
        assert client.get("/ready").json()["snapshot"] == updated

        question = {"query": "What is the registration deposit?", "scope": {"edition": edition}}
        lookup = client.post("/v1/search", json=question).json()
        assert lookup["rankings"]["dense"]
        assert lookup["citations"][lookup["result"][0]]["spans"][0]["url"].endswith(f"/{edition}#page=1")
        assert edition not in client.post("/v1/search", json={"query": question["query"]}).json()["eligible"]
        for provider, model in (("openrouter", "model"), ("groq", "model"), ("ollama", "cloud:test")):
            assert client.post("/v1/runs", json=question | {
                "model": {"provider": provider, "model": model}}).status_code == 422
        assert providers == []
        report = client.post("/v1/runs", json=question).json()
        assert report["report"]["model"] == "local:test"
        assert report["report"]["findings"][0]["citations"][0]["edition"] == edition
        assert client.get("/v1/runs").json()[0]["title"] == "What is the registration deposit"
        assert isinstance(report["report"]["duration_seconds"], float)
        hosted = question | {"model": {"provider": "openrouter", "model": "chosen-upload-model"},
                             "allow_hosted_upload": True}
        hosted_report = client.post("/v1/runs", json=hosted).json()["report"]
        assert hosted_report["findings"][0]["citations"][0]["edition"] == edition
        for provider in ("openrouter", "groq"):
            official = {"query": "What permit is required?", "scope": {"edition": "demo-building"},
                        "model": {"provider": provider, "model": "chosen-model"}}
            assert client.post("/v1/runs", json=official).json()["report"]["provider"] == provider
        assert providers == [("ollama", "local:test"), ("openrouter", "chosen-upload-model"),
                             ("openrouter", "chosen-model"), ("groq", "chosen-model")]

    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/documents").json()[-1]["edition"] == edition
        assert client.get(f"/v1/runs/{report['run_id']}").json() == report


def test_frontend_project_scope_does_not_keep_stale_results(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    app_path = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"
    requests = []

    def request(method, url, *, json, content, timeout):
        route = url.removeprefix("http://127.0.0.1:8000")
        if route == "/v1/runs":
            requests.append(json)
            response = {"report": {"title": "Project check", "status": "abstained", "scope": json["scope"],
                                   "findings": [], "gaps": [{"topic": "scope", "reason": "Missing local rules"}]},
                        "events": []}
        else:
            response = {"/ready": {"fixture": False, "demo_enabled": False},
                        "/v1/models": {"ollama": ["local:test"]},
                        "/v1/documents": [{"edition": "test", "title": "Building regulations"}]}[route]
        return httpx.Response(200, json=response, request=httpx.Request(method, url))

    monkeypatch.setenv("CONSTRUCTION_API_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr("httpx.request", request)
    app = app_test.from_file(app_path).run()
    app.toggle[0].set_value(True).run()
    app.date_input[0].set_value(date(2026, 12, 15))
    app.text_area[0].set_value("Which local rules apply?")
    app.button[0].click().run()
    assert not app.exception
    assert requests[0]["scope"] == {"mode": "project_assessment", "state": "IN-TN", "edition": None,
                                    "as_of": "2026-12-15"}
    assert any("Missing local rules" in warning.value for warning in app.warning)
    app.toggle[0].set_value(False).run()
    assert not app.exception and not app.warning


def test_pilot_backup_restores_the_active_snapshot_and_saved_runs(corpus, tmp_path):
    index, original, raw, sources, encoder = corpus
    private = sources[0].model_copy(update={"edition": f"upload-{sources[0].sha256}",
                                            "file": Path(f"upload-{sources[0].sha256}.pdf")})
    upload = index.root / "uploads" / private.file
    upload.parent.mkdir()
    upload.write_bytes((raw / sources[0].file).read_bytes())
    snapshot = index.build([private], upload.parent, encoder, append=True)
    assert len(snapshot.sources) == len(original.sources) + 1
    route = f"/collections/{snapshot.collection}"
    archive = tmp_path / "backup"
    restored = tmp_path / "restored"
    fixture = index.root / "fixtures" / "fixture.pdf"
    fixture.parent.mkdir()
    fixture.write_bytes(b"fixture bytes")

    def export(request):
        if request.url.path == f"{route}/points/count":
            return httpx.Response(200, json={"result": {"count": len(snapshot.passages)}})
        if request.url.path == f"{route}/snapshots":
            return httpx.Response(200, json={"result": {"name": "active.snapshot"}})
        assert request.url.path == f"{route}/snapshots/active.snapshot"
        return httpx.Response(200, content=b"snapshot bytes" if request.method == "GET" else b"")

    with closing(sqlite3.connect(index.root / "runs.sqlite3")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE reports (id TEXT)")
        db.execute("INSERT INTO reports VALUES ('saved-report')")
        db.commit()
        with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(export)) as client:
            assert save(client, index.root, archive) == snapshot.id

    exists = False

    def import_snapshot(request):
        nonlocal exists
        if request.url.path == f"{route}/exists":
            return httpx.Response(200, json={"result": {"exists": exists}})
        if request.url.path == f"{route}/points/count":
            return httpx.Response(200, json={"result": {"count": len(snapshot.passages)}})
        assert request.url.path == f"{route}/snapshots/upload"
        assert request.url.params["priority"] == "snapshot"
        assert b"snapshot bytes" in request.read()
        exists = True
        return httpx.Response(200)

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(import_snapshot)) as client:
        assert restore(client, restored, archive) == snapshot.id
        with pytest.raises(ValueError, match="already exists"):
            restore(client, tmp_path / "duplicate", archive)
    assert active_snapshot_id(restored) == snapshot.id
    assert (restored / "fixtures" / fixture.name).read_bytes() == fixture.read_bytes()
    assert (restored / "uploads" / upload.name).read_bytes() == upload.read_bytes()
    with closing(sqlite3.connect(restored / "runs.sqlite3")) as db:
        assert db.execute("SELECT id FROM reports").fetchone() == ("saved-report",)
