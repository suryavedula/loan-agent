"""Prompts for the mission loop."""
from __future__ import annotations

RULES = (
    "Rules: the recommendation must be exactly one of proceed, request_info, escalate. "
    "Never use approve/approval/decline wording anywhere: you triage, you do not decide. "
    "Every flag must cite one or more document names taken only from the provided document list. "
    "All data is fictional; amounts are CHF."
)

PLAN_SYSTEM = (
    "You plan the triage of a fictional loan application. Choose relevant skills from the "
    "available list by exact name and list short steps. Return JSON with `skills` and `steps`. " + RULES
)

IMPLEMENT_SYSTEM = (
    "You triage a fictional loan application following the given skills. Return JSON matching "
    "TriageResult: application_id, flags (code, message, cites), recommendation, rationale. " + RULES
)

REPAIR_NOTE = (
    "Your previous output was not valid JSON for the schema ({error}). Return only valid JSON "
    "matching the TriageResult schema."
)


def plan_user(app_json: str, skills: dict) -> str:
    listing = "\n".join(f"- {s.name}: {s.purpose}" for s in skills.values())
    return f"AVAILABLE SKILLS:\n{listing}\n\nAPPLICATION:\n{app_json}"


def implement_user(app, skill_bodies: list[str], steps: list[str], feedback: list[str]) -> str:
    docs = "\n\n".join(f"### {name}\n{text}" for name, text in app.documents.items())
    parts = [
        "SKILLS:\n" + ("\n\n".join(skill_bodies) or "(none)"),
        "STEPS:\n" + ("\n".join(f"- {s}" for s in steps) or "(none)"),
        "APPLICATION:\n" + app.model_dump_json(exclude={"documents"}),
        "DOCUMENT NAMES (cite only these): " + ", ".join(app.documents),
        "DOCUMENTS:\n" + docs,
    ]
    if feedback:
        parts.append("REVIEW FEEDBACK FROM PREVIOUS ATTEMPT (fix all):\n" + "\n".join(f"- {f}" for f in feedback))
    return "\n\n".join(parts)


def report_markdown(app, result, score) -> str:
    lines = [f"# Triage report {app.id}", "", f"Applicant: {app.applicant} (fictional)",
             f"Recommendation: **{result.recommendation}**", f"Score: {score}", "",
             "## Rationale", result.rationale, "", "## Flags"]
    lines += [f"- `{f.code}`: {f.message} (cites: {', '.join(f.cites)})" for f in result.flags] or ["- none"]
    return "\n".join(lines) + "\n"
