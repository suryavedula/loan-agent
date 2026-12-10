"""Notion workspace via the official Notion MCP server (stdio, through langchain-mcp-adapters)."""
from __future__ import annotations

import asyncio
import json
import os
import threading

from lab.domain import TriageResult
from lab.workspace.base import WorkspaceAdapter

QUERY, PATCH, POST = "API-post-database-query", "API-patch-page", "API-post-page"
CHUNK = 2000


def _text(s: str) -> list[dict]:
    return [{"type": "text", "text": {"content": s}}]


def _parse(resp):
    """Tool output may be a JSON string, a dict, or a list of content blocks."""
    if isinstance(resp, tuple):  # (content, artifact)
        resp = resp[0]
    if isinstance(resp, list):
        resp = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in resp)
    if isinstance(resp, str):
        try:
            return json.loads(resp)
        except ValueError:
            return {"raw": resp}
    return resp


class NotionMcpAdapter(WorkspaceAdapter):
    def __init__(self, token: str, database_id: str, _tools: list | None = None):
        self.token, self.database_id = token, database_id
        self._tools = _tools
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._load_lock = threading.Lock()

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    async def _load(self):
        from langchain_mcp_adapters.client import MultiServerMCPClient

        headers = json.dumps({"Authorization": f"Bearer {self.token}", "Notion-Version": "2022-06-28"})
        client = MultiServerMCPClient({"notion": {
            "transport": "stdio",
            "command": "npx",
            "args": ["-y", "@notionhq/notion-mcp-server"],
            "env": {"OPENAPI_MCP_HEADERS": headers, "PATH": os.environ.get("PATH", "")},
        }})
        return await client.get_tools()

    def _tool(self, name: str):
        with self._load_lock:
            if self._tools is None:
                self._tools = self._run(self._load())
        for t in self._tools:
            if t.name == name:
                return t
        raise RuntimeError(
            f"Notion MCP tool {name!r} not found; available tools: {sorted(t.name for t in self._tools)}"
        )

    def _call(self, name: str, args: dict) -> dict:
        tool = self._tool(name)
        return _parse(self._run(tool.ainvoke(args))) or {}

    def upsert_application_status(self, app_id, status, result: TriageResult | None, score):
        props: dict = {
            "Name": {"title": _text(app_id)},
            "Status": {"select": {"name": status}},
        }
        if result is not None:
            props["Recommendation"] = {"select": {"name": result.recommendation}}
            props["Risk flags"] = {"rich_text": _text(", ".join(f.code for f in result.flags))}
        if score is not None:
            props["Review score"] = {"number": score}
        found = self._call(QUERY, {
            "database_id": self.database_id,
            "filter": {"property": "Name", "title": {"equals": app_id}},
        })
        results = found.get("results") or []
        if results:
            page = self._call(PATCH, {"page_id": results[0]["id"], "properties": props})
        else:
            page = self._call(POST, {"parent": {"database_id": self.database_id}, "properties": props})
        return page.get("url", "")

    def create_report_page(self, title, markdown):
        blocks = [
            {"object": "block", "type": "paragraph",
             "paragraph": {"rich_text": _text(markdown[i:i + CHUNK])}}
            for i in range(0, len(markdown), CHUNK)
        ] or [{"object": "block", "type": "paragraph", "paragraph": {"rich_text": _text("")}}]
        parent_page = os.getenv("NOTION_PARENT_PAGE_ID")
        if parent_page:
            args = {"parent": {"page_id": parent_page},
                    "properties": {"title": {"title": _text(title)}}, "children": blocks}
        else:
            args = {"parent": {"database_id": self.database_id},
                    "properties": {"Name": {"title": _text(title)}}, "children": blocks}
        return self._call(POST, args).get("url", "")
