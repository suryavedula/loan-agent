"""Workspace adapter interface."""
from __future__ import annotations

from abc import ABC, abstractmethod

from lab.domain import TriageResult


class WorkspaceAdapter(ABC):
    @abstractmethod
    def upsert_application_status(
        self, app_id: str, status: str, result: TriageResult | None, score: float | None
    ) -> str:
        """Create or update the application's row; returns its URL/path."""

    @abstractmethod
    def create_report_page(self, title: str, markdown: str) -> str:
        """Create a report page; returns its URL/path."""
