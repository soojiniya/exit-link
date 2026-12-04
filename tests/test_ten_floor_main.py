"""Stage 6: pre-registered main-study plans, interruption/resume without double counting,
lossless log compression, orphan clean-up and the paired block analysis."""
import asyncio
import gzip
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

from exit_link.experiments import ten_floor, ten_floor_analysis

BASIC_SHA = "f7db290f75eecf955396a03c0ab0ad1a7e4772752e96bae063cfcf3da90e0c7d"
SUPPLEMENTARY_SHA = "b89785c7a97297c621957dd2b44c3fe62af2a4593ca9c9665af0a09c4ef3bac1"


# ---------------------------------------------------------------- pre-registered designs
def test_registered_designs_are_pinned_and_balanced():
    for design, cells, strata, sha in (("basic", 320, 8, BASIC_SHA), ("supplementary_equal_pause", 80, 2, SUPPLEMENTARY_SHA)):
        selected, schedule = ten_floor.registered_schedule(design)
        assert len(selected) == strata and len(schedule) == cells and ten_floor.schedule_sha256(schedule) == sha
        first = Counter()
        for i in range(0, len(schedule), 2):
            a, b = schedule[i], schedule[i + 1]
            assert (a["condition"], a["fault_timing"], a["repetition"]) == (b["condition"], b["fault_timing"], b["repetition"])
            assert {a["method"], b["method"]} == {"fixed_retry", "exit_link"}
            first[(a["condition"], a["fault_timing"], a["method"])] += 1
        assert set(first.values()) == {10}  # each method runs first in exactly 10 of 20 blocks per stratum
        blocks = Counter(c["repetition"] for c in schedule)
        assert sorted(blocks) == list(range(20)) and set(blocks.values()) == {2 * strata}


def test_registered_settings_match_the_stage6_decision():
    basic, supplementary = ten_floor.design_settings("basic"), ten_floor.design_settings("supplementary_equal_pause")
    for s in (basic, supplementary):
        ten_floor.validate_settings(s)
        assert (s["ttl"], s["max_retries"], s["client_timeout_seconds"], s["observation_window_seconds"]) == (48, 3, 7.5, 9)
        assert s["retry_policy"]["shared"]["deadline_seconds"] == 6.0 and s["node_hop_timeout_seconds"] == 1.5
        assert s["connect_timeout_seconds"] == 0.3 and s["relay_delay_seconds"] == 0.0
        assert {k: s["inflight_hold"][k] for k in ("node", "seconds", "mode")} == dict(node="N8", seconds=0.3, mode="first_transmission")
        assert s["heartbeat"]["state_ttl_seconds"] == 6 and s["heartbeat"]["exit_link"] == "enabled_persistent_streams"
    assert basic["retry_policy"]["shared"]["wait_mode"] == "baseline"
    assert supplementary["retry_policy"]["shared"]["wait_mode"] == "equal_pause"
    assert supplementary["retry_policy"]["shared"]["equal_pause_seconds"] == 0.5


def test_main_and_rehearsal_plans_cannot_be_altered(tmp_path):
    main = ten_floor.prepare_registered(tmp_path / "ten-floor" / "main" / "basic", "basic", "main")
    assert main["purpose"] == "ten_floor_main_study" and main["cells_planned"] == 320 and main["schedule_sha256"] == BASIC_SHA
    rehearsal = ten_floor.prepare_registered(tmp_path / "ten-floor" / "rehearsal" / "basic", "basic", "rehearsal", 2)
    assert rehearsal["purpose"] == "ten_floor_main_rehearsal" and rehearsal["run_id"] != main["run_id"]
    assert rehearsal["schedule"] == main["schedule"][:32]  # the first two blocks of the same schedule
    with pytest.raises(ValueError):
        ten_floor.prepare_registered(tmp_path / "x1", "basic", "rehearsal", 6)
    with pytest.raises(ValueError):
        ten_floor.prepare_registered(tmp_path / "x2", "basic", "main", 5)
    with pytest.raises(ValueError):
        ten_floor.prepare_registered(tmp_path / "x3", "basic_v2", "main")
    with pytest.raises(ValueError):
        ten_floor.prepare(tmp_path / "x4", stage="main")
    plan = json.loads((tmp_path / "ten-floor" / "main" / "basic" / "plan.json").read_text(encoding="utf-8"))
    plan["schedule"][0]["method"], plan["schedule"][1]["method"] = plan["schedule"][1]["method"], plan["schedule"][0]["method"]
    (tmp_path / "ten-floor" / "main" / "basic" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError):
        ten_floor.validate(tmp_path / "ten-floor" / "main" / "basic")


# ---------------------------------------------------------------- interruption, resume, no double counting
def fake_cell_factory(calls, interrupt_at=None):
    async def fake(directory, specification, settings=None):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        calls.append(directory.name)
        (directory / "p").mkdir()
        (directory / "p" / "N1-0.jsonl").write_text(json.dumps(dict(event="node_started", node="N1")) + "\n", encoding="utf-8")
        if interrupt_at is not None and len(calls) == interrupt_at:
            raise KeyboardInterrupt  # the runner dies mid-cell: no checkpoint is written
        method = specification["method"]
        success = 3 if method == "exit_link" else 1
        record = dict(**specification, experiment_id=f"id-{directory.name}", status="completed", comparable=True,
                      cleanup=dict(all_owned_processes_exited=True),
                      messages=[dict(message_id=f"m{i}", position=i, primary_endpoint="success" if i < success else "failure",
                                     arrived_within_deadline=i < success, ack_within_deadline=i < success,
                                     first_arrival_ms=10.0, client_elapsed_ms=10.0, attempt_count=1, outcome="x")
                                for i in range(3)])
        (directory / "trial.json").write_text(json.dumps(record), encoding="utf-8")
        return record
    return fake


def test_interrupted_cell_is_never_counted_twice(tmp_path, monkeypatch):
    plan_dir = tmp_path / "ten-floor" / "rehearsal" / "basic"
    ten_floor.prepare_registered(plan_dir, "basic", "rehearsal", 1)
    calls = []
    monkeypatch.setattr(ten_floor, "run_cell", fake_cell_factory(calls, interrupt_at=3))
    asyncio.run(ten_floor.execute(plan_dir, 2))                       # pause at a cell boundary
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(ten_floor.execute(plan_dir, 10))                  # dies inside the 3rd cell
    with pytest.raises(RuntimeError, match="no checkpoint"):
        asyncio.run(ten_floor.execute(plan_dir, 10))                  # refuses without --resume
    monkeypatch.setattr(ten_floor, "owned_orphans", lambda folder: [])
    plan = asyncio.run(ten_floor.execute(plan_dir, 100, resume=True))
    assert plan["status"] == "completed" and len(plan["completed"]) == 16
    assert [a["folder"] for a in plan["aborted"]] == ["t002"] and plan["aborted"][0]["reason"] == "interrupted_before_checkpoint"
    assert plan["completed"]["2"]["folder"] == "t002-a1" and (plan_dir / "t002").exists()  # interrupted folder kept
    assert calls == ["t000", "t001", "t002", "t002-a1", *[f"t{i:03}" for i in range(3, 16)]]
    _, cells = ten_floor.completed_cells(plan_dir)
    assert len(cells) == 16 and len({c["experiment_id"] for _, c in cells.values()}) == 16
    result = ten_floor_analysis.analyze(plan_dir, resamples=200)
    assert result["cells_completed"] == 16 and result["messages_completed"] == 48
    assert all(r["blocks_analysed"] == 1 for r in result["strata"].values())
    # logs were compressed losslessly and the originals' hashes recorded
    manifest = json.loads((plan_dir / "t000" / "p" / "log_manifest.json").read_text(encoding="utf-8"))
    assert manifest["logs"][0]["log"] == "N1-0.jsonl" and not (plan_dir / "t000" / "p" / "N1-0.jsonl").exists()
    assert ten_floor.cell_events(plan_dir / "t000") == [dict(event="node_started", node="N1")]
    # a completed cell edited afterwards is detected
    trial = plan_dir / "t005" / "trial.json"
    trial.write_text(trial.read_text(encoding="utf-8").replace('"comparable": true', '"comparable": false'), encoding="utf-8")
    with pytest.raises(RuntimeError, match="differs from its checkpoint"):
        ten_floor.completed_cells(plan_dir)


def test_replacement_limit_stops_the_run(tmp_path, monkeypatch):
    plan_dir = tmp_path / "ten-floor" / "rehearsal" / "supp"
    ten_floor.prepare_registered(plan_dir, "supplementary_equal_pause", "rehearsal", 1)
    monkeypatch.setattr(ten_floor, "owned_orphans", lambda folder: [])
    for _ in range(ten_floor.MAX_REPLACEMENTS + 1):
        monkeypatch.setattr(ten_floor, "run_cell", fake_cell_factory([], interrupt_at=1))
        with pytest.raises(KeyboardInterrupt):
            asyncio.run(ten_floor.execute(plan_dir, 10, resume=True))
    with pytest.raises(RuntimeError, match="interrupted more than"):
        asyncio.run(ten_floor.execute(plan_dir, 10, resume=True))


def test_low_disk_pauses_at_a_cell_boundary(tmp_path, monkeypatch):
    plan_dir = tmp_path / "ten-floor" / "rehearsal" / "disk"
    ten_floor.prepare_registered(plan_dir, "supplementary_equal_pause", "rehearsal", 1)
    monkeypatch.setattr(ten_floor, "run_cell", fake_cell_factory([]))
    plan = asyncio.run(ten_floor.execute(plan_dir, 10, min_free_bytes=1 << 62))
    assert plan["status"] == "paused_low_disk" and plan["completed"] == {}


def test_only_owned_orphans_are_found(tmp_path):
    folder = tmp_path / "t007"
    marker = str((folder / "p").resolve())
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "exit_link", marker])
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "exit_link", str(tmp_path / "t008" / "p")])
    try:
        deadline = time.monotonic() + 10
        found = []
        while time.monotonic() < deadline and child.pid not in found:
            found = ten_floor.owned_orphans(folder)
            time.sleep(.2)
        assert child.pid in found and other.pid not in found
        assert ten_floor.terminate([child.pid])[child.pid] == "terminated"
        child.wait(timeout=10)
        assert other.poll() is None
    finally:
        for process in (child, other):
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


# ---------------------------------------------------------------- analysis
def test_sign_test_and_holm():
    assert ten_floor_analysis.sign_test([1 / 3] * 20)["p_value"] == pytest.approx(2 / 2 ** 20)
    assert ten_floor_analysis.sign_test([0] * 20) == dict(n_nonzero=0, positive=0, p_value=1.0)
    assert ten_floor_analysis.sign_test([1, -1, 1, -1])["p_value"] == 1.0
    assert ten_floor_analysis.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def test_unknown_messages_are_not_failures():
    cell = dict(messages=[dict(primary_endpoint="success", ack_within_deadline=True),
                          dict(primary_endpoint="unknown", ack_within_deadline=False),
                          dict(primary_endpoint="failure", ack_within_deadline=False)])
    counts = ten_floor_analysis.cell_counts(cell)
    assert counts["primary"] == dict(success=1, failure=1, unknown=1)
    assert ten_floor_analysis.proportion(counts["primary"]) == 0.5


def test_main_plan_pins_the_preregistration_document(tmp_path, monkeypatch):
    document = tmp_path / "ten-floor-main-study-design.md"
    # write_bytes: write_text would translate "\n" to "\r\n" on Windows and change the bytes under test
    document.write_bytes(b"# plan\r\nfixed\r\n")
    monkeypatch.setattr(ten_floor, "PREREGISTRATION", document)
    plan = ten_floor.prepare_registered(tmp_path / "ten-floor" / "main" / "supp", "supplementary_equal_pause", "main")
    assert plan["preregistration_sha256"] == ten_floor.preregistration_sha256()
    document.write_bytes(b"# plan\nfixed\n")  # CRLF -> LF only: same document
    ten_floor.validate(tmp_path / "ten-floor" / "main" / "supp")
    document.write_bytes(b"# plan\nchanged\n")
    with pytest.raises(ValueError, match="Pre-registration document changed"):
        ten_floor.validate(tmp_path / "ten-floor" / "main" / "supp")
    monkeypatch.setattr(ten_floor, "PREREGISTRATION", tmp_path / "missing.md")
    with pytest.raises(ValueError, match="pre-registration document"):
        ten_floor.prepare_registered(tmp_path / "ten-floor" / "main" / "x", "basic", "main")
