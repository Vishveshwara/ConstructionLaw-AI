"""Date-based lookup for provision histories curated against specific source editions."""

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, model_validator

from src.retrieval.index import Snapshot

DEFAULT_MANIFEST = Path("data/manifests/provisions.json")
PROVISION_ID = r"^[a-z0-9-]+$"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reference(Record):
    edition: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    page: int = Field(ge=1)


class EffectiveDate(Record):
    on: date | None = None
    basis: Literal["express_commencement", "gazette_publication", "unverified"]
    reference: Reference
    authority_url: HttpUrl | None = None

    @model_validator(mode="after")
    def consistent_date_basis(self):
        if (self.basis == "unverified") != (self.on is None):
            raise ValueError("An effective date needs a confirmed basis, or an unverified date must be null")
        if self.basis == "gazette_publication" and self.authority_url is None:
            raise ValueError("A publication-based date needs legal authority")
        return self


class TableRow(Record):
    id: str = Field(min_length=1)
    offence: str = Field(min_length=1)
    maximum: str = Field(min_length=1)


class Amendment(Record):
    remove_rows: list[str] = Field(min_length=1)
    effective: EffectiveDate


class History(Record):
    id: str = Field(pattern=PROVISION_ID)
    label: str
    state: str
    scope_note: str
    checked_through: date

    def validate_dates(self, dates: list[EffectiveDate]):
        previous = None
        for effective in dates:
            when = effective.on
            if when is None:
                continue
            if (previous is not None and when <= previous) or when > self.checked_through:
                raise ValueError("Effective dates must increase within the checked period")
            previous = when


class ProvisionHistory(History):
    commencement: EffectiveDate
    base_table: Reference
    rows: list[TableRow] = Field(min_length=1)
    proviso: str
    amendments: list[Amendment]

    @property
    def first_source(self) -> Reference:
        return self.base_table

    @model_validator(mode="after")
    def consistent_history(self):
        remaining = {row.id for row in self.rows}
        if len(remaining) != len(self.rows):
            raise ValueError("Table row IDs must be unique")
        for amendment in self.amendments:
            removed = set(amendment.remove_rows)
            if len(removed) != len(amendment.remove_rows) or not removed <= remaining:
                raise ValueError("An amendment must remove existing rows exactly once")
            remaining -= removed
        self.validate_dates([self.commencement, *(amendment.effective for amendment in self.amendments)])
        return self


class TextVersion(Record):
    effective: EffectiveDate
    summary: str = Field(min_length=1)
    supporting_pages: list[Reference] = Field(default_factory=list)


class TextHistory(History):
    versions: list[TextVersion] = Field(min_length=1)

    @property
    def first_source(self) -> Reference:
        return self.versions[0].effective.reference

    @model_validator(mode="after")
    def consistent_history(self):
        self.validate_dates([version.effective for version in self.versions])
        return self


def read_provisions(path: Path = DEFAULT_MANIFEST) -> dict[str, ProvisionHistory | TextHistory]:
    histories = TypeAdapter(list[ProvisionHistory | TextHistory]).validate_json(path.read_bytes())
    by_id = {history.id: history for history in histories}
    if len(by_id) != len(histories):
        raise ValueError("Provision IDs must be unique")
    return by_id


def _citation(reference: Reference, snapshot: Snapshot, state: str) -> dict | None:
    source = snapshot.sources.get(reference.edition)
    if (source is None or source.sha256 != reference.sha256 or source.state != state
            or source.review_status in {"disputed", "withdrawn"} or source.reference_only):
        return None
    if not any(passage.edition == reference.edition and any(
        span.pdf_page == reference.page for span in passage.spans
    ) for passage in snapshot.passages.values()):
        return None
    return {"title": source.title, "edition": source.edition, "page": reference.page,
            "url": f"{str(source.url).split('#', 1)[0]}#page={reference.page}"}


def lookup_provision(history: ProvisionHistory | TextHistory, as_of: date, snapshot: Snapshot) -> dict:
    result = {
        "provision_id": history.id, "label": history.label, "state": history.state,
        "scope_note": history.scope_note, "checked_through": history.checked_through.isoformat(),
        "snapshot": snapshot.id, "as_of": as_of.isoformat(), "status": "resolved", "version": None,
    }
    if as_of > history.checked_through:
        return result | {"status": "outside_review_period", "reason": "The requested date is after the source review."}

    if isinstance(history, TextHistory):
        dates = [version.effective for version in history.versions]
        references = [reference for version in history.versions
                      for reference in (version.effective.reference, *version.supporting_pages)]
    else:
        dates = [history.commencement, *(amendment.effective for amendment in history.amendments)]
        references = [history.base_table, *(item.reference for item in dates)]
    citations = {}
    for reference in references:
        citation = _citation(reference, snapshot, history.state)
        if citation is None:
            return result | {"status": "source_unavailable",
                             "reason": f"Expected source page unavailable for {reference.edition}."}
        citations[reference.edition, reference.page] = citation

    start = dates[0]
    if start.on is not None and as_of < start.on:
        if isinstance(history, TextHistory):
            return result | {"status": "outside_review_period",
                             "reason": "The requested date is before the first version tracked here.",
                             "citation": citations[start.reference.edition, start.reference.page]}
        return result | {"status": "before_commencement", "reason": "The requested date precedes commencement.",
                         "citation": citations[start.reference.edition, start.reference.page]}

    for item in dates:
        if item.on is None:
            return result | {"status": "unverified_effective_date",
                             "reason": "An effective date in this provision history is unverified.",
                             "citation": citations[item.reference.edition, item.reference.page]}
        if item.basis == "gazette_publication" and snapshot.sources[item.reference.edition].publication_date != item.on:
            return result | {"status": "unverified_effective_date",
                             "reason": "The recorded effective date conflicts with the Gazette publication date.",
                             "citation": citations[item.reference.edition, item.reference.page]}

    if isinstance(history, TextHistory):
        return result | {"version": _text_version(history, as_of, citations)}

    removed = set()
    applied = []
    end = None
    current = start
    for amendment in history.amendments:
        change = amendment.effective
        assert change.on is not None
        if change.on > as_of:
            end = change.on
            break
        removed.update(amendment.remove_rows)
        current = change
        applied.append({
            "effective_on": change.on.isoformat(), "basis": change.basis,
            "authority_url": str(change.authority_url) if change.authority_url else None,
            "removed_rows": list(amendment.remove_rows),
            "citation": citations[change.reference.edition, change.reference.page],
        })

    assert current.on is not None
    return result | {"version": {
        "effective_from": current.on.isoformat(),
        "effective_to_exclusive": end.isoformat() if end else None,
        "date_basis": current.basis,
        "rows": [row.model_dump() for row in history.rows if row.id not in removed],
        "proviso": history.proviso,
        "base_citation": citations[history.base_table.edition, history.base_table.page],
        "commencement_citation": citations[start.reference.edition, start.reference.page],
        "applied_amendments": applied,
    }}


def _text_version(history: TextHistory, as_of: date, citations: dict) -> dict:
    current = history.versions[0]
    end = None
    for version in history.versions[1:]:
        assert version.effective.on is not None
        if version.effective.on > as_of:
            end = version.effective.on.isoformat()
            break
        current = version
    effective = current.effective
    assert effective.on is not None
    pages = dict.fromkeys((reference.edition, reference.page)
                          for reference in (effective.reference, *current.supporting_pages))
    return {
        "effective_from": effective.on.isoformat(),
        "effective_to_exclusive": end,
        "date_basis": effective.basis,
        "text": current.summary,
        "citations": [citations[page] for page in pages],
        "authority_url": str(effective.authority_url) if effective.authority_url else None,
    }
