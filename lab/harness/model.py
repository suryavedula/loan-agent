"""Chat model protocol and implementations."""
from __future__ import annotations

import os
import threading
from typing import Protocol

from pydantic import BaseModel

_ZERO = {"input_tokens": 0, "output_tokens": 0}


class ChatModel(Protocol):
    last_usage: dict

    def invoke_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel: ...


class _UsageMixin:
    """Per-thread last_usage so parallel missions do not see each other's usage."""

    @property
    def last_usage(self) -> dict:
        local = self.__dict__.setdefault("_usage_local", threading.local())
        return dict(getattr(local, "usage", _ZERO))

    @last_usage.setter
    def last_usage(self, value: dict) -> None:
        local = self.__dict__.setdefault("_usage_local", threading.local())
        local.usage = dict(value)


class FakeExhausted(IndexError):
    pass


class FakeChatModel(_UsageMixin):
    def __init__(self, responses: list[dict | str]):
        self.responses = list(responses)
        self._lock = threading.Lock()
        self.last_usage = dict(_ZERO)

    def invoke_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        with self._lock:
            if not self.responses:
                raise FakeExhausted("FakeChatModel has no scripted responses left")
            resp = self.responses.pop(0)
        self.last_usage = dict(_ZERO)
        if isinstance(resp, str):
            return schema.model_validate_json(resp)
        return schema.model_validate(resp)


class OpenAIChatModel(_UsageMixin):
    def __init__(self, model_name: str | None = None):
        self.model_name = model_name or os.environ.get("MODEL_NAME") or "gpt-4o-mini"
        self.last_usage = dict(_ZERO)
        self._llm = None

    def invoke_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        if self._llm is None:
            from langchain_openai import ChatOpenAI

            self._llm = ChatOpenAI(model=self.model_name)
        structured = self._llm.with_structured_output(schema, include_raw=True)
        out = structured.invoke([("system", system), ("user", user)])
        raw, parsed, err = out.get("raw"), out.get("parsed"), out.get("parsing_error")
        meta = getattr(raw, "usage_metadata", None) or {}
        self.last_usage = {
            "input_tokens": int(meta.get("input_tokens", 0) or 0),
            "output_tokens": int(meta.get("output_tokens", 0) or 0),
        }
        if err is not None:
            raise err
        if isinstance(parsed, dict):
            parsed = schema.model_validate(parsed)
        if parsed is None:
            raise RuntimeError("model returned no parsed output and no parsing error")
        return parsed
