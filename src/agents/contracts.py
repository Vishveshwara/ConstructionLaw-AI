from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Worker = Literal["building", "legal", "safety"]
WORKER_GOALS = {
    "building": "Find planning, authority, permit, setback, and occupancy provisions.",
    "legal": "Find registration, developer obligations, qualifications, and exceptions.",
    "safety": "Find fire, accessibility, worker safety, and environmental evidence.",
}


class Task(BaseModel):
    worker: Worker
    query: str = Field(min_length=3, max_length=500)
    edition: str | None = None


class Plan(BaseModel):
    tasks: list[Task] = Field(max_length=3)
    missing_facts: list[str] = Field(default_factory=list, max_length=8)


class ResearchTask(Task):
    part: str | None = None


class Finding(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    citations: list[str] = Field(max_length=5)


class Findings(BaseModel):
    findings: list[Finding] = Field(max_length=5)


class FocusedFindings(BaseModel):
    findings: list[Finding] = Field(max_length=1)


class ClaimAssessment(BaseModel):
    claim_id: str = Field(min_length=1, max_length=50)
    evidence_supported: bool = Field(strict=True)
    relevant_to_question: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=400)


class Review(BaseModel):
    decisions: list[ClaimAssessment] = Field(max_length=15)


class ReportConflict(BaseModel):
    claim_ids: tuple[str, str]
    reason: str = Field(min_length=1, max_length=400)


ReportGap = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class QuestionPart(BaseModel):
    part: ReportGap
    claim_ids: list[str] = Field(max_length=15)


class CoverageReview(BaseModel):
    parts: list[QuestionPart] = Field(min_length=1, max_length=8)
    conflicts: list[ReportConflict] = Field(max_length=15)
    missing_facts: list[ReportGap] = Field(max_length=8)


class ReportReview(BaseModel):
    conflicts: list[ReportConflict] = Field(max_length=15)
    unanswered_parts: list[ReportGap] = Field(max_length=8)
    missing_facts: list[ReportGap] = Field(max_length=8)
    parts: list[QuestionPart] = Field(default_factory=list, max_length=8)
