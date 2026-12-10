from pathlib import Path

import pytest

from lab.skills import Skill, load_skills

SKILLS = Path(__file__).resolve().parent.parent / "skills"


def test_loads_three_skills_with_purpose():
    skills = load_skills(SKILLS)
    assert set(skills) == {"affordability-check", "document-consistency", "missing-docs"}
    for name, s in skills.items():
        assert isinstance(s, Skill)
        assert s.name == name
        assert s.purpose.strip()
        assert "## Inputs" in s.body and "## Steps" in s.body and "## Output" in s.body


def test_missing_front_matter_field_raises(tmp_path):
    (tmp_path / "bad.md").write_text("---\nname: x\n---\nbody\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_skills(tmp_path)
