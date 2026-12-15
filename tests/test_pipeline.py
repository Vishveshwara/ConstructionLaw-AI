from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException

from scripts.fixture import fixture_sources
from src.agents.reasoning import FixtureReasoner
from src.agents.workflow import build_graph, run_input
from src.api.main import create_app
from src.config import Settings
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


def test_rank_metrics_and_fusion():
    score = rank_metrics(["a", "x", "a", "b", "y", "c"], dict.fromkeys("abcd", 1))
    assert score == pytest.approx({"precision": 0.6, "recall": 0.75, "mrr": 1, "ndcg": 0.73659})
    assert reciprocal_rank_fusion(["a", "a", "b"], ["b", "a"]) == [
        ("a", pytest.approx(1 / 61 + 1 / 62)),
        ("b", pytest.approx(1 / 62 + 1 / 61)),
    ]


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
