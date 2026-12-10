import json
import logging

import pytest

from lab.domain import RiskFlag, TriageResult
from lab.workspace import LocalAdapter, NotionMcpAdapter, make_workspace


def _result():
    return TriageResult(
        application_id="app-001",
        flags=[RiskFlag(code="HIGH_DTI", message="m", cites=["x"])],
        recommendation="escalate",
        rationale="r",
    )


def test_local_writes_status_and_page(tmp_path):
    ws = LocalAdapter(tmp_path)
    p = ws.upsert_application_status("app-001", "triaged", _result(), 0.8)
    data = json.loads(open(p, encoding="utf-8").read())
    assert data["status"] == "triaged" and data["recommendation"] == "escalate"
    assert data["score"] == 0.8 and data["flags"][0]["code"] == "HIGH_DTI"
    ws.upsert_application_status("app-001", "done", None, None)
    assert json.loads(open(p, encoding="utf-8").read())["status"] == "done"
    rp = ws.create_report_page("Weekly Report", "# Hi")
    assert rp.endswith(".md") and open(rp, encoding="utf-8").read() == "# Hi"


def test_factory_falls_back_to_local(monkeypatch, tmp_path, caplog):
    for k in ("NOTION_TOKEN", "NOTION_DATABASE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))
    with caplog.at_level(logging.WARNING):
        ws = make_workspace()
    assert isinstance(ws, LocalAdapter)
    assert "Notion not configured; using local workspace" in caplog.text


class FakeTool:
    def __init__(self, name, response):
        self.name, self.response, self.calls = name, response, []

    async def ainvoke(self, args):
        self.calls.append(args)
        return json.dumps(self.response)


def _notion(existing):
    query = FakeTool("API-post-database-query", {"results": [{"id": "pg1"}] if existing else []})
    patch = FakeTool("API-patch-page", {"id": "pg1", "url": "https://n/pg1"})
    post = FakeTool("API-post-page", {"id": "pg2", "url": "https://n/pg2"})
    ad = NotionMcpAdapter("tok", "db1", _tools=[query, patch, post])
    return ad, query, patch, post


def test_notion_upsert_patches_existing():
    ad, query, patch, post = _notion(True)
    url = ad.upsert_application_status("app-001", "triaged", _result(), 0.8)
    assert url == "https://n/pg1" and not post.calls
    assert query.calls[0]["database_id"] == "db1"
    assert query.calls[0]["filter"]["title"]["equals"] == "app-001"
    args = patch.calls[0]
    assert args["page_id"] == "pg1"
    assert args["properties"]["Status"]["select"]["name"] == "triaged"
    assert args["properties"]["Review score"]["number"] == 0.8


def test_notion_upsert_creates_when_missing():
    ad, query, patch, post = _notion(False)
    url = ad.upsert_application_status("app-001", "triaged", _result(), None)
    assert url == "https://n/pg2" and not patch.calls
    args = post.calls[0]
    assert args["parent"] == {"database_id": "db1"}
    props = args["properties"]
    assert props["Name"]["title"][0]["text"]["content"] == "app-001"
    assert props["Recommendation"]["select"]["name"] == "escalate"
    assert props["Risk flags"]["rich_text"][0]["text"]["content"] == "HIGH_DTI"
    assert "Review score" not in props


def test_notion_missing_tool_lists_names():
    ad = NotionMcpAdapter("t", "d", _tools=[FakeTool("other", {})])
    with pytest.raises(RuntimeError, match="other.*|API-post-database-query") as ei:
        ad.upsert_application_status("a", "s", None, None)
    assert "other" in str(ei.value) and "API-post-database-query" in str(ei.value)


def test_notion_package_is_pinned_and_used_in_spawn_args():
    from lab.workspace import notion_mcp

    assert "@1." in notion_mcp.NOTION_MCP_PACKAGE
    ad = NotionMcpAdapter("t", "d", _tools=[])
    assert notion_mcp.NOTION_MCP_PACKAGE in ad._server_config()["args"]
