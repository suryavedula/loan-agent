"""Mission state and plan schema."""
from __future__ import annotations

from typing import TypedDict

from pydantic import BaseModel, Field


class MissionPlan(BaseModel):
    skills: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)


class MissionState(TypedDict, total=False):
    application: dict          # Application.model_dump()
    plan: dict | None          # MissionPlan.model_dump()
    result: dict | None        # TriageResult.model_dump()
    report: dict | None        # RubricReport.model_dump()
    attempts: int
    status: str | None         # done | rejected | needs_human | budget_exceeded
    approval: dict | None
    workspace_url: str | None
    error: str | None
