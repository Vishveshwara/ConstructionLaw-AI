import json
from pathlib import Path

import pytest

from src.agents.contracts import CoverageReview, Finding, Findings, Plan, Task
from src.agents.reasoning import FixtureReasoner, StructuredReasoner
from src.agents.sources import CENTRAL, PLANNING, STATE, attribution_error
from src.agents.workflow import build_graph, run_input
from src.ingestion.legal_chunker import chunk_pages
from src.ingestion.pdf_parser import Page
from src.ingestion.registry import read_manifest
from src.retrieval.hybrid import Search
from src.retrieval.index import Snapshot
from src.retrieval.models import FixtureEncoder
from src.schemas import Passage, Scope, Span

DATA = Path(__file__).resolve().parents[1] / "data"
CASES = {c["id"]: c for c in map(json.loads, (DATA / "evaluation/answers.jsonl").read_bytes().splitlines())}


@pytest.fixture
def search(monkeypatch):
    encoder = FixtureEncoder()
    samples = {
        CENTRAL: ("Section 44", "The central appeal provision."),
        STATE: ("Rule 18", "The interest rate formula."),
        PLANNING: ("Section 79", "An appeal from a section 49 decision."),
    }
    sources = {s.edition: s for s in read_manifest(DATA / "manifests/pilot.json") if s.edition in samples}
    passages = {e: Passage(id=e, edition=e, provision=label,
                           spans=[Span(pdf_page=1, start=0, end=len(text), text=text)])
                for e, (label, text) in samples.items()}
    index = Search(Snapshot("test", encoder.identity, sources, passages, []), None, encoder)
    # Even a defective retriever that ignores filters cannot leak another edition to a worker.
    monkeypatch.setattr(index, "search", lambda *args, **kwargs: {"result": list(samples), "warnings": []})
    return index


class MisdirectedPlanner(FixtureReasoner):
    def plan(self, question, scope, *, workers):
        self.catalogue = workers
        return Plan(tasks=[Task(worker="legal", query="central appeal period", edition=CENTRAL)],
                    missing_facts=["The answer to the question"])


def run(search, case, reasoner, editions=None):
    graph = build_graph(search, reasoner, model_source_editions=search.snapshot.sources if editions is None else editions)
    return graph.invoke(run_input(CASES[case]["query"], Scope(**CASES[case]["scope"])))


def test_planning_question_overrides_wrong_worker_and_filters_results(search):
    planner = MisdirectedPlanner()
    result = run(search, "AN-15", planner)
    assert set(planner.catalogue) == {"building"}
    assert CENTRAL not in str(planner.catalogue)
    task, = result["plan"]
    assert (task["worker"], task["edition"]) == ("building", PLANNING)
    passage = result["history"][0]["passages"][PLANNING]
    assert "Section 79" in passage and "Planning Act" in passage
    assert result["report"]["status"] == "complete"
    assert result["report"]["missing_facts"] == []
    assert result["report"]["findings"][0]["citations"][0]["edition"] == PLANNING
    denied = run(search, "AN-15", planner, {CENTRAL})
    assert denied["report"]["status"] == "abstained"
    assert not any(e.get("model_called") for e in denied["events"])


@pytest.mark.parametrize("case", ["AN-11", "AN-12"])
def test_same_domain_research_preserves_each_edition_even_on_retry(search, case):
    class RetryState(MisdirectedPlanner):
        def find(self, question, task, passages, feedback):
            assert list(passages) == [task.edition]
            if task.edition == STATE and not feedback:
                return Findings(findings=[])
            return super().find(question, task, passages, feedback)

    result = run(search, case, RetryState())
    assert [(t["worker"], t["edition"]) for t in result["plan"]] == [("legal", CENTRAL), ("legal", STATE)]
    central, state = result["plan"]
    assert "central" in central["part"] and "Tamil Nadu" not in central["part"]
    assert "Tamil Nadu" in state["part"] and "central" not in state["part"]
    assert ("complaint" if case == "AN-11" else "interest") in state["query"]
    assert sorted(t["edition"] for t in result["history"]) == sorted([CENTRAL, STATE, STATE])
    assert result["report"]["status"] == "complete"
    partial = run(search, case, MisdirectedPlanner(), {CENTRAL})
    assert partial["report"]["status"] == "partial"
    assert STATE in partial["report"]["gaps"][0]["reason"]


@pytest.mark.parametrize("claim", [
    "Under the Tamil Nadu RERA Act the promoter must repair the defect.",
    "The Planning Act sets the deadline.",
    "The central RERA Act provides this in Section 79.",
    "The original Tamil Nadu rules specify a rate.",
])
def test_misattribution_blocked_before_model_judgment(search, claim):
    class WrongLaw(MisdirectedPlanner):
        def find(self, question, task, passages, feedback):
            return Findings(findings=[Finding(text=claim, citations=[CENTRAL])])

        def judge(self, *args):
            pytest.fail("A definite attribution mismatch must not reach the judge")

    result = run(search, "AN-07", WrongLaw())
    assert result["report"]["status"] == "abstained"
    assert not result["report"]["findings"]
    assert all(f["findings"][0]["attribution_error"] for f in result["history"])


def test_explicit_cross_reference_is_allowed(search):
    error = attribution_error("Under Section 79 the Planning Act permits an appeal from a Section 49 decision.",
                              [search.snapshot.passages[PLANNING]], search.snapshot.sources)
    assert not error


def test_repeated_evidence_without_an_answer_stops_model_calls(search):
    class Empty(MisdirectedPlanner):
        calls = 0

        def find(self, question, task, passages, feedback):
            self.calls += 1
            return Findings(findings=[])

    reasoner = Empty()
    result = run(search, "AN-15", reasoner)
    assert reasoner.calls == 2
    assert result["report"]["status"] == "abstained"
    assert "No new evidence" in result["report"]["gaps"][0]["reason"]


def test_wrong_form_is_blocked(search):
    evidence = search.snapshot.passages[STATE].model_copy(update={"provision": "Form M"})
    assert attribution_error("File Form N", [evidence], search.snapshot.sources)
    assert not attribution_error("File Form M", [evidence], search.snapshot.sources)


def test_compound_answer_cannot_append_an_unsupported_exception(search):
    class ExtraCondition(MisdirectedPlanner):
        def find(self, question, task, passages, feedback):
            findings = super().find(question, task, passages, feedback)
            if task.edition == CENTRAL:
                findings.findings[0].text += " Unless the agreement specifies another rate."
            return findings

    result = run(search, "AN-12", ExtraCondition())
    assert result["report"]["status"] == "partial"
    assert [f["text"] for f in result["report"]["findings"]] == ["The interest rate formula."]


def test_definition_and_prescribing_actor_need_direct_support(search):
    sample = '(zd) "Member" means an appointed member. The rate is as prescribed.'
    passage = search.snapshot.passages[CENTRAL].model_copy(update={
        "provision": "Section 2", "spans": [Span(pdf_page=5, start=0, end=len(sample), text=sample)]})
    def check(text):
        return attribution_error(text, [passage], search.snapshot.sources)

    assert check("Section 2(zd) clarifies that 'interest' means the rate payable.")
    assert check("The rate is prescribed by the Authority.")
    assert not check("Section 2(zd) states that 'Member' means an appointed member.")
    assert not check("The rate is as prescribed.")


def test_incompatible_user_selection_never_widens_scope(search):
    graph = build_graph(search, MisdirectedPlanner(), model_source_editions=search.snapshot.sources)
    result = graph.invoke(run_input(CASES["AN-15"]["query"], Scope(edition=CENTRAL)))
    assert result["report"]["status"] == "abstained"
    assert PLANNING in result["report"]["gaps"][0]["reason"]
    assert not any(e.get("model_called") for e in result["events"])


@pytest.mark.parametrize("answer_ids", [["T1.1.1"], [], ["unknown"]])
def test_report_coverage_checks_known_claims_and_specific_gaps(answer_ids):
    class Reviewer(StructuredReasoner):
        def _call(self, schema, instruction, data):
            assert schema is CoverageReview
            return schema(parts=[{"part": "Which approval?", "claim_ids": ["T1.1.1"]},
                                 {"part": "Lead time", "claim_ids": answer_ids}],
                          conflicts=[], missing_facts=["Invented project address"])

    def review():
        return Reviewer().review_report("Which approval and when?", {"mode": "source_lookup"},
                                        [{"claim_id": "T1.1.1", "text": "Approval before transfer."}], {}, [])

    if answer_ids == ["unknown"]:
        with pytest.raises(ValueError, match="unknown finding"):
            review()
    else:
        result = review()
        assert result.unanswered_parts == ([] if answer_ids else ["Lead time"])
        assert result.missing_facts == []


@pytest.mark.parametrize(("case", "words"), [
    ("AN-16", ["CMDA", "delegation order"]),
    ("AN-17", ["portal manual", "completion-certificate"]),
    ("AN-18", ["Pune", "Maharashtra"]),
    ("AN-19", ["revenue village", "land-use"]),
    ("AN-20", ["registry entry", "registration certificate"]),
])
def test_assessment_explains_unavailable_evidence_without_model_call(search, case, words):
    result = run(search, case, MisdirectedPlanner())
    assert result["report"]["status"] == "abstained"
    assert not any(e.get("model_called") for e in result["events"])
    assert all(word in result["report"]["gaps"][0]["reason"] for word in words)


def test_gazette_forms_are_separate_from_last_rule(search):
    pages = [Page(1, None, "1. Reporting.\nText\nFORM ‘I’\nRegistration notice\n"),
             Page(2, None, "continued\nFORM 'J'\nApplication\nANNEXURE ‘A’\nAgreement\n")]
    passages = chunk_pages(search.snapshot.sources[STATE], "digest", pages, FixtureEncoder().count)
    assert [p.provision for p in passages] == ["Rule 1", "Form I", "Form J", "Annexure A"]
    assert "continued" in passages[1].text
    assert "Registration notice" not in passages[0].text
