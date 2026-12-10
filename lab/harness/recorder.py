"""Record/replay of non-deterministic calls (model + tools)."""
from __future__ import annotations

import hashlib
import importlib
import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from lab.harness.model import ChatModel, _UsageMixin


class ReplayMismatch(Exception):
    pass


def _encode(result: Any) -> dict:
    if isinstance(result, BaseModel):
        cls = type(result)
        return {"model": f"{cls.__module__}:{cls.__qualname__}", "value": result.model_dump(mode="json")}
    return {"model": None, "value": result}


def _decode(entry: dict) -> Any:
    path = entry.get("model")
    if not path:
        return entry["value"]
    mod, _, qual = path.partition(":")
    obj: Any = importlib.import_module(mod)
    for part in qual.split("."):
        obj = getattr(obj, part)
    return obj.model_validate(entry["value"])


class Recorder:
    def __init__(self, mode: Literal["record", "replay", "off"], path: Path):
        self.mode = mode
        self.path = Path(path)
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str], int] = defaultdict(int)
        self._entries: dict[tuple[str, str, int], dict] = {}
        if mode == "record":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("", encoding="utf-8")
        if mode == "replay":
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raise ReplayMismatch(f"replay file not found: {self.path}") from None
            for line in text.splitlines():
                if line.strip():
                    e = json.loads(line)
                    self._entries[(e["kind"], e["key"], e["ordinal"])] = e

    def call(self, kind: str, key: str, fn: Callable[[], Any]) -> Any:
        if self.mode == "off":
            return fn()
        if self.mode == "replay":
            with self._lock:
                ordinal = self._counts[(kind, key)]
                self._counts[(kind, key)] += 1
            entry = self._entries.get((kind, key, ordinal))
            if entry is None:
                raise ReplayMismatch(f"no recorded entry for ({kind!r}, {key!r}, #{ordinal})")
            return _decode(entry)
        with self._lock:
            ordinal = self._counts[(kind, key)]
            self._counts[(kind, key)] += 1
        result = fn()
        with self._lock:
            row = {"kind": kind, "key": key, "ordinal": ordinal, **_encode(result)}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        return result


class RecordingChatModel(_UsageMixin):
    def __init__(self, inner: ChatModel, recorder: Recorder):
        self.inner = inner
        self.recorder = recorder
        self.last_usage = {"input_tokens": 0, "output_tokens": 0}

    def invoke_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        digest = hashlib.sha256((system + "\x00" + user).encode()).hexdigest()[:16]
        key = f"{schema.__name__}:{digest}"
        live = {"ran": False}

        def run():
            live["ran"] = True
            return self.inner.invoke_json(system, user, schema)

        out = self.recorder.call("model", key, run)
        self.last_usage = dict(self.inner.last_usage) if live["ran"] else {"input_tokens": 0, "output_tokens": 0}
        return out
