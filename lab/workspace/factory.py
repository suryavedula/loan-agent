from __future__ import annotations

import logging
import os
from pathlib import Path

from lab.workspace.base import WorkspaceAdapter
from lab.workspace.local import LocalAdapter

log = logging.getLogger(__name__)


def make_workspace() -> WorkspaceAdapter:
    token, db = os.getenv("NOTION_TOKEN"), os.getenv("NOTION_DATABASE_ID")
    if token and db:
        from lab.workspace.notion_mcp import NotionMcpAdapter

        return NotionMcpAdapter(token, db)
    log.warning("Notion not configured; using local workspace")
    return LocalAdapter(Path(os.getenv("WORKSPACE_DIR", "out")))
