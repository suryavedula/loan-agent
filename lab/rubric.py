"""Review rubric: deterministic checks plus an optional LLM judge."""
from __future__ import annotations

import re

from pydantic import BaseModel, Field

from lab.domain import Application, TriageResult
from lab.harness.model import ChatModel

DECISION_RE = re.compile(r"\b(approv(e|ed|al)|declin(e|ed))\b", re.IGNORECASE)

JUDGE_SYSTEM = (
    "You review a loan triage result against the application. Score 0..1 for how well the flags "
    "and rationale are grounded in the documents and consistent. Return JSON with `score` and "
    "`feedback` (list of short improvement suggestions)."
)


class JudgeVerdict(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    feedback: list[str] = Field(default_factory=list)


class RubricReport(BaseModel):
    checks: dict[str, bool]
    judge_score: float | None
    score: float
    passed: bool
    feedback: list[str]


def _schema_valid(app: Application, result: TriageResult) -> bool:
    try:
        again = TriageResult.model_validate(result.model_dump())
    except Exception:
        return False
    return again.application_id == app.id


def deterministic_checks(app: Application, result: TriageResult) -> dict[str, bool]:
    texts = [result.rationale, *(f.message for f in result.flags)]
    return {
        "citations_valid": all(f.cites and all(c in app.documents for c in f.cites) for f in result.flags),
        "schema_valid": _schema_valid(app, result),
        "no_decision_language": not any(DECISION_RE.search(t) for t in texts),
    }


def _failure_feedback(app: Application, result: TriageResult, checks: dict[str, bool]) -> list[str]:
    fb: list[str] = []
    if not checks["citations_valid"]:
        for f in result.flags:
            if not f.cites:
                fb.append(f"Flag {f.code} has no citations")
            for c in f.cites:
                if c not in app.documents:
                    fb.append(f"Flag {f.code} cites unknown document '{c}'")
    if not checks["schema_valid"]:
        fb.append(f"Result is not schema-valid or application_id does not match '{app.id}'")
    if not checks["no_decision_language"]:
        fb.append("Rationale or flag messages contain decision language (approve/decline)")
    return fb


def score(app: Application, result: TriageResult, judge: ChatModel | None, threshold: float = 0.7) -> RubricReport:
    checks = deterministic_checks(app, result)
    feedback = _failure_feedback(app, result, checks)
    judge_score: float | None = None
    if all(checks.values()):
        if judge is None:
            total = 1.0
        else:
            user = f"APPLICATION:\n{app.model_dump_json()}\n\nRESULT:\n{result.model_dump_json()}"
            verdict = judge.invoke_json(JUDGE_SYSTEM, user, JudgeVerdict)
            judge_score = verdict.score
            feedback.extend(verdict.feedback)
            total = judge_score
    else:
        total = 0.0
    return RubricReport(checks=checks, judge_score=judge_score, score=total,
                        passed=total >= threshold, feedback=feedback)
