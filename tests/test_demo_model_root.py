import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_demo_model_honours_lab_root(tmp_path, monkeypatch):
    dest = tmp_path / "data" / "applications"
    shutil.copytree(ROOT / "data" / "applications", dest)
    for p in dest.iterdir():  # make the override observably different from the checkout
        if p.name.startswith("app-002"):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            break
    monkeypatch.setenv("LAB_ROOT", str(tmp_path))
    from lab.demo_model import RuleBasedChatModel
    m = RuleBasedChatModel()
    assert m.data_dir == dest
