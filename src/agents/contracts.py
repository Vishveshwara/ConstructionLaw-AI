from typing import Literal

from pydantic import BaseModel, Field

Worker = Literal["building", "legal", "safety"]
WORKER_GOALS = {
    "building": "Find planning, authority, permit, setback, and occupancy provisions.",
    "legal": "Find registration, developer obligations, qualifications, and exceptions.",
    "safety": "Find fire, accessibility, worker safety, and environmental evidence.",
}


class Task(BaseModel):
    worker: Worker
    query: str = Field(min_length=3, max_length=500)


class Plan(BaseModel):
    tasks: list[Task] = Field(max_length=3)
    missing_facts: list[str] = Field(default_factory=list, max_length=8)


class Finding(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    citations: list[str] = Field(min_length=1, max_length=5)


class Findings(BaseModel):
    findings: list[Finding] = Field(max_length=5)


class Decision(BaseModel):
    task_id: str
    accepted: bool
    explanation: str = Field(max_length=500)


class Review(BaseModel):
    decisions: list[Decision] = Field(max_length=3)
