from lab.domain import Application, RiskFlag, TriageResult
from lab.harness.model import FakeChatModel
from lab.rubric import score


def _app():
    return Application(id="app-1", applicant="A", amount_chf=1000, term_months=12,
                       monthly_income_chf=5000, monthly_debt_chf=100,
                       documents={"payslip": "x", "bank_statement": "y"})


def _result(cites=("payslip",), rationale="Looks fine, needs review."):
    return TriageResult(application_id="app-1",
                        flags=[RiskFlag(code="DTI_HIGH", message="High DTI", cites=list(cites))],
                        recommendation="escalate", rationale=rationale)


def test_flag_citing_missing_doc_fails():
    rep = score(_app(), _result(cites=("foo",)), judge=None)
    assert rep.checks["citations_valid"] is False
    assert rep.score == 0 and not rep.passed
    assert "Flag DTI_HIGH cites unknown document 'foo'" in rep.feedback


def test_decision_language_fails():
    rep = score(_app(), _result(rationale="Loan approved."), judge=None)
    assert rep.checks["no_decision_language"] is False
    assert rep.score == 0 and not rep.passed


def test_all_pass_with_judge_08_passes():
    judge = FakeChatModel([{"score": 0.8, "feedback": ["tighten rationale"]}])
    rep = score(_app(), _result(), judge=judge)
    assert all(rep.checks.values())
    assert rep.judge_score == 0.8 and rep.score == 0.8 and rep.passed
    assert "tighten rationale" in rep.feedback


def test_no_judge_scores_one():
    rep = score(_app(), _result(), judge=None)
    assert rep.score == 1.0 and rep.judge_score is None and rep.passed
