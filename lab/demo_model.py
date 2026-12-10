"""Deterministic rule-based ChatModel so the demo runs without an API key."""
from __future__ import annotations

import os
import re
from pathlib import Path

from pydantic import BaseModel

from lab.domain import Application, TriageResult, RiskFlag, load_applications
from lab.harness.model import _UsageMixin, _ZERO
from lab.graph.state import MissionPlan

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def default_data_dir() -> Path:
    """Evaluated at call time so LAB_ROOT (same logic as lab.cli.lab_root) is honoured."""
    return Path(os.environ.get("LAB_ROOT") or DEFAULT_ROOT) / "data" / "applications"


REQUIRED = ("payslip", "employment_letter", "bank_statement")
GROSS_RE = re.compile(r"gross[^\n]*?CHF\s*([\d',\.]+)", re.IGNORECASE)


def _gross(text: str) -> float | None:
    m = GROSS_RE.search(text)
    if not m:
        return None
    try:
        return float(re.sub(r"[',]", "", m.group(1)).rstrip("."))
    except ValueError:
        return None


class RuleBasedChatModel(_UsageMixin):
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self._apps: dict[str, Application] | None = None
        self.last_usage = dict(_ZERO)

    def _app(self, user: str) -> Application:
        if self._apps is None:
            self._apps = {a.id: a for a in load_applications(self.data_dir)}
        m = re.search(r"app-\d+", user)
        if not m or m.group(0) not in self._apps:
            raise ValueError("RuleBasedChatModel: no known application id in prompt")
        return self._apps[m.group(0)]

    def invoke_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        self.last_usage = dict(_ZERO)
        name = schema.__name__
        if name == "MissionPlan":
            return schema.model_validate(MissionPlan(
                skills=["affordability-check", "document-consistency", "missing-docs"],
                steps=["Check affordability", "Compare stated income with payslip", "Check document completeness"],
            ).model_dump())
        if name == "JudgeVerdict":
            return schema.model_validate({"score": 0.9, "feedback": []})
        if name == "TriageResult":
            return schema.model_validate(self._triage(self._app(user)).model_dump())
        raise ValueError(f"RuleBasedChatModel cannot answer schema {name}")

    def _triage(self, app: Application) -> TriageResult:
        docs = app.documents
        flags: list[RiskFlag] = []
        dti = app.monthly_debt_chf / app.monthly_income_chf if app.monthly_income_chf else 0.0
        if dti > 0.40:
            cites = [d for d in ("payslip", "bank_statement") if d in docs] or list(docs)[:1]
            flags.append(RiskFlag(code="DTI_HIGH", cites=cites,
                                  message=f"Debt-to-income ratio is {dti:.0%}, above the 40% guideline."))
        gross = _gross(docs.get("payslip", ""))
        if gross and app.monthly_income_chf and abs(app.monthly_income_chf - gross) / gross > 0.10:
            flags.append(RiskFlag(code="INCOME_MISMATCH", cites=["payslip"],
                                  message=f"Stated income CHF {app.monthly_income_chf:,.0f} differs from "
                                          f"payslip gross CHF {gross:,.0f}."))
        missing = [d for d in REQUIRED if d not in docs]
        if missing:
            flags.append(RiskFlag(code="MISSING_DOC", cites=list(docs)[:1],
                                  message=f"Missing document(s): {', '.join(missing)}."))
        codes = {f.code for f in flags}
        if not codes:
            rec, why = "proceed", "Documents are complete and consistent with the stated figures."
        elif codes == {"MISSING_DOC"}:
            rec, why = "request_info", "Documents are incomplete; the missing items should be requested."
        else:
            rec, why = "escalate", "Flagged findings need review by a credit officer."
        return TriageResult(application_id=app.id, flags=flags, recommendation=rec, rationale=why)
