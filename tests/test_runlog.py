"""RunLogger — the run directory layout of POC-IMPL §9.4."""

from __future__ import annotations

import json
import re
import threading

from anima_agent.runlog import RunLogger, make_run_id


def test_run_id_format(tmp_path):
    rid = make_run_id("mock_bank")
    assert re.fullmatch(r"mock_bank-\d{8}-\d{6}", rid)

    log = RunLogger.create(tmp_path, "shard_bank")
    assert re.fullmatch(r"shard_bank-\d{8}-\d{6}", log.run_id)
    assert log.run_dir.is_dir()
    assert log.run_dir.parent == tmp_path


def test_run_id_is_the_directory_name(tmp_path):
    log = RunLogger(tmp_path / "mock_bank-20260825-120000")
    assert log.run_id == "mock_bank-20260825-120000"


def test_meta_merges_instead_of_overwriting(tmp_path):
    log = RunLogger(tmp_path / "mock_bank-20260825-120000")
    log.meta({"scenario": "mock_bank", "start": "2026-08-25T12:00:00"})
    log.meta({"stop": "done", "usage": {"input_tokens": 10}})
    merged = log.meta({"stop": "max_turns"})

    assert merged["scenario"] == "mock_bank"
    assert merged["usage"] == {"input_tokens": 10}
    assert merged["stop"] == "max_turns"
    assert merged["run_id"] == "mock_bank-20260825-120000"
    assert json.loads(log.meta_path.read_text())["scenario"] == "mock_bank"


def test_tool_call_and_turn_rows_carry_run_id_and_ts(tmp_path):
    log = RunLogger(tmp_path / "mock_bank-20260825-120000")
    log.tool_call({"tool_call_idx": 0, "tool_name": "look", "ok": True})
    log.turn({"turn": 1, "message_id": "msg_1", "assistant_text": "thinking about gold"})

    (call,) = log.read_jsonl("tool_calls.jsonl")
    (turn,) = log.read_jsonl("turns.jsonl")
    assert call["run_id"] == turn["run_id"] == "mock_bank-20260825-120000"
    assert call["ts"] and turn["ts"]
    assert call["tool_name"] == "look"
    assert turn["message_id"] == "msg_1"


def test_rows_are_one_json_object_per_line(tmp_path):
    log = RunLogger(tmp_path / "m-20260825-120000")
    for i in range(3):
        log.tool_call({"tool_call_idx": i, "result_text": "line one\nline two"})
    lines = log.tool_calls_path.read_text().splitlines()
    assert len(lines) == 3
    assert [json.loads(line)["tool_call_idx"] for line in lines] == [0, 1, 2]


def test_appends_are_thread_safe(tmp_path):
    log = RunLogger(tmp_path / "m-20260825-120000")

    def write(n):
        for i in range(20):
            log.tool_call({"tool_call_idx": n * 20 + i})

    threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    rows = log.read_jsonl("tool_calls.jsonl")
    assert len(rows) == 80
    assert sorted(r["tool_call_idx"] for r in rows) == list(range(80))


def test_write_text_and_stderr_handle(tmp_path):
    log = RunLogger(tmp_path / "m-20260825-120000")
    p = log.write_text("system_prompt.txt", "You are Anima, ...")
    assert p.read_text() == "You are Anima, ..."

    handle = log.open_stderr("bridge.log")
    handle.write(b"map data loaded\n")
    log.close()
    assert log.path("bridge.log").read_bytes() == b"map data loaded\n"


def test_non_serializable_values_do_not_break_a_row(tmp_path):
    log = RunLogger(tmp_path / "m-20260825-120000")
    log.tool_call({"tool_call_idx": 0, "obs_before": {"pos": object()}})
    (row,) = log.read_jsonl("tool_calls.jsonl")
    assert "object" in row["obs_before"]["pos"]
