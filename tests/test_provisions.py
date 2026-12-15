from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.ingestion.registry import read_manifest
from src.retrieval.index import Snapshot
from src.retrieval.provisions import EffectiveDate, ProvisionHistory, TextHistory, lookup_provision, read_provisions
from src.schemas import Passage, Span


@pytest.fixture
def rule_36():
    history = read_provisions()["tn-rera-rule-36-1"]
    editions = {source.edition: source for source in read_manifest(Path("data/manifests/pilot.json"))}
    references = [history.base_table, history.commencement.reference, history.amendments[0].effective.reference]
    sources = {ref.edition: deepcopy(editions[ref.edition]) for ref in references}
    passages = {}
    for ref in references:
        key = f"{ref.edition}:{ref.page}"
        passages[key] = Passage(id=key, edition=ref.edition, provision=history.label,
                                 spans=[Span(pdf_page=ref.page, start=0, end=12, text="Fixture text")])
    return history, Snapshot("fixture-snapshot", "fixture-model", sources, passages, [])


@pytest.mark.parametrize(("as_of", "expected_rows", "start", "exclusive_end"), [
    (date(2026, 11, 5), ["section-59-2", "section-64", "section-66", "section-68"], "2017-06-22", "2026-11-06"),
    (date(2026, 11, 6), ["section-59-2", "section-64", "section-66"], "2026-11-06", None),
    (date(2026, 11, 7), ["section-59-2", "section-64", "section-66"], "2026-11-06", None),
])
def test_as_of_preserves_unaffected_rows_and_proviso(rule_36, as_of, expected_rows, start, exclusive_end):
    history, snapshot = rule_36
    result = lookup_provision(history, as_of, snapshot)
    assert result["status"] == "resolved"
    assert result["snapshot"] == snapshot.id
    version = result["version"]
    assert version["effective_from"] == start
    assert version["effective_to_exclusive"] == exclusive_end
    assert version["rows"] == [row.model_dump() for row in history.rows if row.id in expected_rows]
    assert version["proviso"] == history.proviso
    assert version["base_citation"]["url"].endswith("#page=13")
    assert version["commencement_citation"]["url"].endswith("#page=1")
    if version["applied_amendments"]:
        change, = version["applied_amendments"]
        assert change["removed_rows"] == ["section-68"]
        assert change["basis"] == "gazette_publication"
        assert change["citation"]["edition"] == "tn-rera-2026-rule36-amendment"
        assert change["citation"]["url"].endswith("#page=1")
        assert change["authority_url"]


def test_unverified_date_withholds_selection(rule_36):
    history, snapshot = rule_36
    start = history.amendments[0].effective
    history.amendments[0].effective = EffectiveDate(basis="unverified", reference=start.reference)
    result = lookup_provision(history, date(2026, 11, 7), snapshot)
    assert result["status"] == "unverified_effective_date"
    assert result["version"] is None
    assert result["citation"]["edition"] == "tn-rera-2026-rule36-amendment"


def test_publication_date_mismatch_withholds_selection(rule_36):
    history, snapshot = rule_36
    snapshot.sources["tn-rera-2026-rule36-amendment"].publication_date = date(2026, 11, 5)
    result = lookup_provision(history, date(2026, 11, 7), snapshot)
    assert result["status"] == "unverified_effective_date"
    assert result["version"] is None


@pytest.mark.parametrize("problem", ["checksum", "state", "page", "missing"])
def test_unmatched_provenance_withholds_selection(rule_36, problem):
    history, snapshot = rule_36
    base = history.base_table
    if problem == "checksum":
        snapshot.sources[base.edition].sha256 = "0" * 64
    elif problem == "state":
        snapshot.sources[base.edition].state = "IN-KA"
    elif problem == "page":
        del snapshot.passages[f"{base.edition}:{base.page}"]
    else:
        del snapshot.sources[base.edition]
    result = lookup_provision(history, date(2026, 11, 7), snapshot)
    assert result["status"] == "source_unavailable"
    assert result["version"] is None


def test_before_commencement_and_after_review_boundary(rule_36):
    history, snapshot = rule_36
    before = lookup_provision(history, date(2017, 6, 21), snapshot)
    after = lookup_provision(history, date(2026, 12, 16), snapshot)
    assert before["status"] == "before_commencement"
    assert before["citation"]["page"] == 1 and before["version"] is None
    assert after["status"] == "outside_review_period" and after["version"] is None


def test_invalid_row_amendment_is_rejected(rule_36):
    history, _ = rule_36
    data = history.model_dump()
    data["amendments"][0]["remove_rows"] = ["nonexistent-row"]
    with pytest.raises(ValidationError, match="remove existing rows"):
        ProvisionHistory.model_validate(data)


@pytest.fixture
def building_histories():
    histories = {key: history for key, history in read_provisions().items() if isinstance(history, TextHistory)}
    sources = {source.edition: source for source in read_manifest(Path("data/manifests/pilot.json"))}
    passages = {}
    for history in histories.values():
        for version in history.versions:
            for ref in (version.effective.reference, *version.supporting_pages):
                key = f"{ref.edition}:{ref.page}"
                passages[key] = Passage(id=key, edition=ref.edition, provision=history.label,
                                         spans=[Span(pdf_page=ref.page, start=0, end=12, text="Fixture text")])
    return histories, Snapshot("fixture-snapshot", "fixture-model", sources, passages, [])


@pytest.mark.parametrize(("provision", "day", "edition", "fragment"), [
    ("2-58", "2026-10-25", "tncdbr-2019-original", "18.30 m"),
    ("2-58", "2026-10-26", "tncdbr-amendment-2026-460", "19.50 m"),
    ("39-25", "2026-06-14", "tncdbr-amendment-2023-247", "Government for approval"),
    ("39-25", "2026-06-15", "tncdbr-amendment-2026-285", "CMDA grants or refuses"),
    ("47-8", "2020-01-30", "tncdbr-2019-original", "0.5% to TANGEDCO"),
    ("47-8", "2020-01-31", "tncdbr-amendment-2020-41", "may go to TANGEDCO or the local body"),
    ("47-8", "2026-06-30", "tncdbr-amendment-2026-300", "reserves and maintains"),
    ("2-105-d", "2026-10-09", "tncdbr-amendment-2026-441", "Grade I"),
    ("2-105-b", "2024-07-22", "tncdbr-amendment-2024-237", "built-up area"),
    ("2-105-b", "2026-12-02", "tncdbr-amendment-2025-459", "10 m"),
    ("2-105-b", "2026-12-03", "tncdbr-amendment-2026-513", "commercial buildings"),
    ("9-2", "2024-03-10", "tncdbr-2019-original", "above 12 m"),
    ("9-2", "2024-03-11", "tncdbr-amendment-2024-100", "above 14 m"),
])
def test_building_provisions_resolve_to_the_expected_notice(building_histories, provision, day, edition, fragment):
    histories, snapshot = building_histories
    result = lookup_provision(histories[f"tncdbr-rule-{provision}"], date.fromisoformat(day), snapshot)
    assert result["status"] == "resolved"
    version = result["version"]
    assert version["citations"][0]["edition"] == edition
    assert fragment in version["text"]
    if provision == "47-8" and day == "2026-06-30":
        assert len(version["citations"]) == 3
    if provision == "39-25":
        assert [citation["page"] for citation in version["citations"]] == [1, 2]


def test_building_history_does_not_extrapolate_earlier_untracked_text(building_histories):
    histories, snapshot = building_histories
    result = lookup_provision(histories["tncdbr-rule-39-25"], date(2023, 7, 2), snapshot)
    assert result["status"] == "outside_review_period"
    assert result["version"] is None


def test_building_history_requires_the_page_with_overlapping_evidence(building_histories):
    histories, snapshot = building_histories
    del snapshot.passages["tncdbr-amendment-2020-41:7"]
    result = lookup_provision(histories["tncdbr-rule-47-8"], date(2026, 6, 30), snapshot)
    assert result["status"] == "source_unavailable"
    assert result["version"] is None


@pytest.mark.parametrize(("day", "fragment", "gazettes"), [
    ("2024-03-10", "3 dwelling units", []),
    ("2024-03-11", "8 dwelling units or 750 sq m", [101, 100]),
    ("2024-06-27", "8 dwelling units or 750 sq m", [101, 100]),
    ("2024-06-28", "commercial buildings", [210, 100, 101]),
])
def test_completion_certificate_history_keeps_both_march_notices(building_histories, day, fragment, gazettes):
    histories, snapshot = building_histories
    result = lookup_provision(histories["tncdbr-rule-20-1"], date.fromisoformat(day), snapshot)
    assert result["status"] == "resolved"
    version = result["version"]
    assert fragment in version["text"]
    assert ("commercial buildings" in version["text"]) == (210 in gazettes)
    assert [(citation["edition"], citation["page"]) for citation in version["citations"]] == [
        *((f"tncdbr-amendment-2024-{issue}", 1) for issue in gazettes),
        ("tncdbr-2019-original", 26),
        ("tncdbr-2019-original", 27),
    ]


def test_completion_certificate_history_requires_both_march_notices_for_later_versions(building_histories):
    histories, snapshot = building_histories
    del snapshot.passages["tncdbr-amendment-2024-101:1"]
    result = lookup_provision(histories["tncdbr-rule-20-1"], date(2024, 6, 28), snapshot)
    assert result["status"] == "source_unavailable"
    assert result["version"] is None


@pytest.mark.parametrize(("day", "notice", "fragment"), [
    ("2026-11-04", "tn-planning-swp-and-commencement-2025", "proviso requiring prior concurrence"),
    ("2026-11-05", "tn-planning-amendment-2026-commencement", "omits the wetland-specific"),
])
def test_planning_act_tracks_the_express_commencement_dates(building_histories, day, notice, fragment):
    histories, snapshot = building_histories
    result = lookup_provision(histories["tn-planning-section-47-a-2"], date.fromisoformat(day), snapshot)
    assert result["status"] == "resolved"
    version = result["version"]
    assert version["date_basis"] == "express_commencement"
    assert version["citations"][0]["edition"] == notice
    assert fragment in version["text"]
    assert any(citation["edition"] == "tn-planning-amendment-act-38-2025" and citation["page"] == 33
               for citation in version["citations"])


def test_planning_filing_history_starts_with_the_2025_portal_text(building_histories):
    histories, snapshot = building_histories
    history = histories["tn-planning-section-49-1"]
    assert lookup_provision(history, date(2025, 10, 27), snapshot)["version"] is None
    version = lookup_provision(history, date(2025, 10, 28), snapshot)["version"]
    assert version["effective_from"] == "2025-10-28"
    assert "Single Window Portal" in version["text"]
