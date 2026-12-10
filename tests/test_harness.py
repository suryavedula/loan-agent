import pytest
from pydantic import ValidationError

from lab.domain import RiskFlag
from lab.harness.audit import AuditLog
from lab.harness.limits import Budget, BudgetExceeded
from lab.harness.model import FakeChatModel, FakeExhausted, OpenAIChatModel
from lab.harness.recorder import Recorder, RecordingChatModel, ReplayMismatch


def test_audit_appends_and_reads(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.write("r1", "m1", "triage", "start", {"a": 1})
    log.write("r2", "m1", "triage", "start", {})
    log.write("r1", "m1", "triage", "end", {"b": 2})
    rows = log.read("r1")
    assert [r["event"] for r in rows] == ["start", "end"]
    assert rows[0]["payload"] == {"a": 1} and "ts" in rows[0] and rows[0]["mission_id"] == "m1"


def test_budget_exceeded():
    b = Budget(max_tokens=10, max_tool_calls=2)
    b.charge(tokens=10, tool_calls=2)
    assert (b.tokens, b.tool_calls) == (10, 2)
    with pytest.raises(BudgetExceeded):
        b.charge(tokens=1)
    with pytest.raises(BudgetExceeded):
        Budget(100, 1).charge(tool_calls=2)


def test_fake_model_returns_scripted():
    m = FakeChatModel([{"code": "X", "message": "m"}, '{"code": "Y", "message": "n"}', "not json"])
    assert m.invoke_json("s", "u", RiskFlag).code == "X"
    assert m.invoke_json("s", "u", RiskFlag).code == "Y"
    with pytest.raises(ValidationError):
        m.invoke_json("s", "u", RiskFlag)
    with pytest.raises(FakeExhausted):
        m.invoke_json("s", "u", RiskFlag)
    assert m.last_usage == {"input_tokens": 0, "output_tokens": 0}


def test_openai_model_constructs_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert OpenAIChatModel().model_name


def test_record_then_replay_same_output(tmp_path):
    path = tmp_path / "rec.jsonl"
    inner = FakeChatModel([{"code": "A", "message": "1"}, {"code": "B", "message": "2"}])
    rec = RecordingChatModel(inner, Recorder("record", path))
    out = [rec.invoke_json("s", "u", RiskFlag) for _ in range(2)]

    class Boom:
        last_usage = {}

        def invoke_json(self, *a):
            raise AssertionError("inner called")

    rep = RecordingChatModel(Boom(), Recorder("replay", path))
    again = [rep.invoke_json("s", "u", RiskFlag) for _ in range(2)]
    assert again == out and isinstance(again[0], RiskFlag)


def test_replay_exhausted_raises(tmp_path):
    path = tmp_path / "rec.jsonl"
    r = Recorder("record", path)
    r.call("tool", "k", lambda: {"v": 1})
    rp = Recorder("replay", path)
    assert rp.call("tool", "k", lambda: None) == {"v": 1}
    with pytest.raises(ReplayMismatch):
        rp.call("tool", "k", lambda: None)
    with pytest.raises(ReplayMismatch):
        rp.call("tool", "other", lambda: None)


def test_recorder_off_just_calls(tmp_path):
    r = Recorder("off", tmp_path / "x.jsonl")
    assert r.call("t", "k", lambda: 5) == 5
    assert not (tmp_path / "x.jsonl").exists()


def test_replay_missing_file_raises(tmp_path):
    p = tmp_path / "nope.jsonl"
    with pytest.raises(ReplayMismatch, match="nope.jsonl"):
        Recorder("replay", p)


def test_record_ordinals_reserved_in_call_order(tmp_path):
    import json

    p = tmp_path / "r.jsonl"
    r = Recorder("record", p)

    # nested call: inner fn runs while outer's ordinal is already reserved
    r.call("t", "k", lambda: r.call("t", "k", lambda: "second") + "!")
    rows = [json.loads(line) for line in p.read_text().splitlines()]
    by_ord = {row["ordinal"]: row["value"] for row in rows}
    # outer call reserved ordinal 0 before running; inner got 1 (call order, not finish order)
    assert by_ord == {0: "second!", 1: "second"}


def test_record_truncates_existing_file(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text('{"stale": 1}\n')
    Recorder("record", p).call("t", "k", lambda: 1)
    assert "stale" not in p.read_text()


def test_last_usage_is_per_thread():
    import threading
    from types import SimpleNamespace

    barrier = threading.Barrier(2)

    class FakeLLM:
        def with_structured_output(self, schema, include_raw=True):
            return self

        def invoke(self, msgs):
            n = int(msgs[1][1])
            barrier.wait(timeout=5)
            raw = SimpleNamespace(usage_metadata={"input_tokens": n, "output_tokens": n * 2})
            return {"raw": raw, "parsed": RiskFlag(code="c", message="m"), "parsing_error": None}

    m = OpenAIChatModel("x")
    m._llm = FakeLLM()
    seen = {}

    def work(n):
        m.invoke_json("s", str(n), RiskFlag)
        barrier.wait(timeout=5)  # both finished before either reads
        seen[n] = m.last_usage

    ts = [threading.Thread(target=work, args=(n,)) for n in (3, 7)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert seen[3] == {"input_tokens": 3, "output_tokens": 6}
    assert seen[7] == {"input_tokens": 7, "output_tokens": 14}
