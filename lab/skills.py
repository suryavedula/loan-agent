"""Markdown skill loader: YAML front matter (name, purpose) + markdown body."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Skill:
    name: str
    purpose: str
    body: str


def _parse(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path.name}: missing YAML front matter")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError(f"{path.name}: unterminated YAML front matter") from None
    meta = yaml.safe_load("\n".join(lines[1:end])) or {}
    if not isinstance(meta, dict):
        raise ValueError(f"{path.name}: front matter must be a mapping")
    name, purpose = meta.get("name"), meta.get("purpose")
    if not name or not purpose:
        raise ValueError(f"{path.name}: front matter requires 'name' and 'purpose'")
    body = "\n".join(lines[end + 1 :]).strip()
    return Skill(name=str(name), purpose=str(purpose), body=body)


def load_skills(dir: Path) -> dict[str, Skill]:
    """Load every *.md skill under `dir`, keyed by skill name."""
    skills: dict[str, Skill] = {}
    for p in sorted(Path(dir).glob("*.md")):
        s = _parse(p)
        skills[s.name] = s
    return skills
