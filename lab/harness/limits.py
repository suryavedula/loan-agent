"""Run budget: token and tool-call ceilings."""
from __future__ import annotations

import threading


class BudgetExceeded(Exception):
    pass


class Budget:
    def __init__(self, max_tokens: int, max_tool_calls: int):
        self.max_tokens = max_tokens
        self.max_tool_calls = max_tool_calls
        self.tokens = 0
        self.tool_calls = 0
        self._lock = threading.Lock()

    def charge(self, tokens: int = 0, tool_calls: int = 0) -> None:
        with self._lock:
            self.tokens += tokens
            self.tool_calls += tool_calls
            if self.tokens > self.max_tokens:
                raise BudgetExceeded(f"tokens {self.tokens} > {self.max_tokens}")
            if self.tool_calls > self.max_tool_calls:
                raise BudgetExceeded(f"tool_calls {self.tool_calls} > {self.max_tool_calls}")
