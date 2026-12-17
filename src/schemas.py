from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, model_validator


class Source(BaseModel):
    edition: str = Field(pattern=r"^[a-z0-9_-]+$")
    title: str
    authority: str
    instrument: str
    state: str
    authority_area: str | None = None
    domain: str
    target_provision: str | None = None
    amends_edition: str | None = None
    layout: Literal["default", "numbered", "numbered_forms", "numbered_gazette", "decimal",
                    "compiled_act", "central_gazette_act"] = "default"
    url: HttpUrl
    file: Path
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    pdf_pages: tuple[int, int] | None = None
    publication_date: date | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    reviewed_through: date | None = None
    review_status: Literal["pending", "verified", "disputed", "withdrawn"] = "pending"
    allow_index: bool = False
    allow_excerpt: bool = False
    allow_model: bool = False
    demo_only: bool = False
    reference_only: bool = False

    @model_validator(mode="after")
    def validate_interval(self):
        if self.effective_from and self.effective_to and self.effective_to <= self.effective_from:
            raise ValueError("effective_to must follow effective_from")
        if self.pdf_pages and not 1 <= self.pdf_pages[0] <= self.pdf_pages[1]:
            raise ValueError("pdf_pages must be an ascending, one-based range")
        return self


class Scope(BaseModel):
    mode: Literal["source_lookup", "project_assessment"] = "source_lookup"
    edition: str | None = None
    state: str | None = None
    authority_area: str | None = None
    as_of: date | None = None
    domain: str | None = None

    @model_validator(mode="after")
    def assessment_scope(self):
        if self.mode == "project_assessment" and (not self.state or self.as_of is None):
            raise ValueError("Project assessment requires both state and as_of")
        return self

    def allows(self, source: Source) -> bool:
        if source.review_status in {"disputed", "withdrawn"}:
            return False
        if self.edition and source.edition != self.edition:
            return False
        if source.reference_only and (self.mode != "source_lookup" or self.edition != source.edition):
            return False
        if self.state and source.state not in {"IN", self.state}:
            return False
        if source.authority_area and self.authority_area != source.authority_area:
            if not (self.mode == "source_lookup" and self.edition == source.edition):
                return False
        if self.domain and self.domain != source.domain:
            return False
        if self.mode == "source_lookup":
            return True
        return (
            not source.demo_only
            and source.review_status == "verified"
            and source.effective_from is not None
            and source.effective_from <= self.as_of
            and source.reviewed_through is not None
            and self.as_of <= source.reviewed_through
            and (source.effective_to is None or self.as_of < source.effective_to)
        )


class Span(BaseModel):
    pdf_page: int
    printed_page: str | None = None
    start: int
    end: int
    text: str


class Passage(BaseModel):
    id: str
    edition: str
    provision: str
    spans: list[Span]

    @property
    def text(self) -> str:
        return "\n".join(span.text for span in self.spans)

    @property
    def search_text(self) -> str:
        return f"{self.provision}\n{self.text}"
