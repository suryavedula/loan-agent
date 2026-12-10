from lab.workspace.base import WorkspaceAdapter
from lab.workspace.factory import make_workspace
from lab.workspace.local import LocalAdapter
from lab.workspace.notion_mcp import NotionMcpAdapter

__all__ = ["WorkspaceAdapter", "LocalAdapter", "NotionMcpAdapter", "make_workspace"]
