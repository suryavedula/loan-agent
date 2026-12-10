from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.domain import TriageResult, load_applications

DATA = Path(__file__).resolve().parent.parent / "data" / "applications"


def test_loads_six_applications():
    apps = load_applications(DATA)
    assert len(apps) == 6
    assert [a.id for a in apps] == [f"app-00{i}" for i in range(1, 7)]
    for a in apps:
        assert len(a.documents) >= 1


def test_recommendation_rejects_approve():
    with pytest.raises(ValidationError):
        TriageResult(application_id="app-001", flags=[], recommendation="approve", rationale="x")


def test_recommendation_accepts_valid_values():
    for rec in ("proceed", "request_info", "escalate"):
        assert TriageResult(application_id="a", flags=[], recommendation=rec, rationale="x").recommendation == rec
