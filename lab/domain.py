"""Domain models and loader for the Loan Agent Lab (all data is fictional, amounts in CHF)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class Application(BaseModel):
    id: str
    applicant: str
    amount_chf: float
    term_months: int
    monthly_income_chf: float
    monthly_debt_chf: float
    documents: dict[str, str] = Field(default_factory=dict)


class RiskFlag(BaseModel):
    code: str
    message: str
    cites: list[str] = Field(default_factory=list)


class TriageResult(BaseModel):
    application_id: str
    flags: list[RiskFlag] = Field(default_factory=list)
    recommendation: Literal["proceed", "request_info", "escalate"]
    rationale: str


def load_applications(dir: Path) -> list[Application]:
    """Load every app-* folder under `dir`, sorted by id; docs/*.md become documents keyed by file stem."""
    apps: list[Application] = []
    for app_dir in sorted(Path(dir).glob("app-*")):
        if not (app_dir / "application.json").is_file():
            continue
        raw = json.loads((app_dir / "application.json").read_text(encoding="utf-8"))
        raw.pop("fictional", None)
        docs_dir = app_dir / "docs"
        raw["documents"] = {
            p.stem: p.read_text(encoding="utf-8")
            for p in sorted(docs_dir.glob("*.md"))
        } if docs_dir.is_dir() else {}
        raw["id"] = app_dir.name
        apps.append(Application(**raw))
    return apps
