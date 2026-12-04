"""Robust study runner: schedule balance, output separation, attempt mapping, C4 causality,
pre-registration gate; real-TCP cleanup and result fields (EXIT_LINK_ROBUST_REAL_TCP=1)."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from exit_link.experiments import study, ten_floor
from exit_link_robust import runner

REAL = os.environ.get("EXIT_LINK_ROBUST_REAL_TCP") == "1"


def test_main_schedule_is_williams_balanced():
    schedule = runner.build_schedule("main")
    assert len(schedule) == 352 and len(schedule) // 4 == 88
    blocks = {}
    for cell in schedule:
        blocks.setdefault(cell["block_index"], []).append(cell)
    for cells in blocks.values():
        assert sorted(c["method"] for c in cells) == sorted(runner.METHODS)
        assert [c["position_in_block"] for c in cells] == [0, 1, 2, 3]
        assert len({c["condition"] for c in cells}) == 1
    for name, n in runner.MAIN_BLOCKS.items():
        for method in runner.METHODS:
            for position in range(4):
                count = sum(1 for c in schedule if c["condition"] == name and c["method"] == method
                            and c["position_in_block"] == position)
                assert count == n // 4, (name, method, position)
    # first-order carry-over: every ordered pair of different methods is adjacent equally often per 4 blocks
    pairs = {}
    for cells in blocks.values():
        for a, b in zip(cells, cells[1:]):
            pairs[(a["method"], b["method"])] = pairs.get((a["method"], b["method"]), 0) + 1
    assert len(pairs) == 12 and len(set(pairs.values())) == 1


def test_schedule_is_deterministic_and_seeded():
    assert runner.build_schedule("main") == runner.build_schedule("main")
    assert runner.build_schedule("main") != runner.build_schedule("main", seed=1)


def test_main_matrix_matches_design():
    assert len(runner.MAIN_CONDITIONS) == 16 and sum(runner.MAIN_BLOCKS.values()) == 88
    c4 = [s for s in runner.MAIN_CONDITIONS.values() if s["kind"] == "second"]
    assert {s["second"] for s in c4} == {"N12", "N13"} and all(s["second_at"] == 1.0 and s["hold_node"] == "N11" for s in c4)


def test_pilot_uses_no_main_fault_location():
    def faults(conditions):
        return set().union(*[runner.faulted_nodes(s) for s in conditions.values()])
    assert not faults(runner.MAIN_CONDITIONS) & faults(runner.PILOT_CONDITIONS)


@pytest.mark.parametrize("path", ["data/measured/ten-floor/robust-x", "data/measured/fair-retry/ten-floor-robust/x",
                                  "data/measured/elsewhere/x"])
def test_output_refuses_other_studies(tmp_path, path):
    with pytest.raises(ValueError):
        runner.check_output(tmp_path / path)


def test_output_accepts_own_root(tmp_path):
    assert runner.check_output(tmp_path / "ten-floor-robust" / "pilot-1").name == "pilot-1"


def test_main_needs_frozen_preregistration(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "preregistration", lambda: ("abc", False))
    with pytest.raises(ValueError, match="frozen"):
        runner.prepare(tmp_path / "ten-floor-robust" / "main-x", "main")


def test_existing_study_hashes_exclude_the_robust_package():
    for hashes in (ten_floor.source_hashes(), study.source_hashes()):
        assert not any("exit_link_robust" in key for key in hashes)
    own = runner.source_hashes()
    assert any(k.startswith("exit_link_robust/") for k in own) and "exit_link/communication/node.py" in own


# ---------------------------------------------------------------- arrived_by_attempt (exact attempt id)
def test_same_route_retries_map_to_the_real_attempt():
    route = runner.PRIMARY
    attempts = [dict(attempt=i + 1, route=route, ttl_sent=48 - 10 * i) for i in range(4)]
    assert runner.map_arrival_to_attempt(dict(route=route, ttl=8), attempts) == (4, "ttl_route_exact")
    assert runner.map_arrival_to_attempt(dict(route=route, ttl=38), attempts) == (1, "ttl_route_exact")
    assert runner.map_arrival_to_attempt(dict(route=runner.BACKUP, ttl=28), attempts)[0] is None


# ---------------------------------------------------------------- C4 causality from timestamps
def c4_record(kill_ns, arrival_ms):
    t0 = 1_000_000_000
    msg = dict(position=0, message_id="m1", started_perf_ns=t0 + 50_000_000, first_arrival_ms=arrival_ms,
               attempts=[dict(attempt=1, route=runner.PRIMARY, ttl_sent=48), dict(attempt=2, route=["N1", "N3", "N5", "N7", "N9", "N11", "N12"], ttl_sent=38)])
    return dict(t0_perf_ns=t0, messages=[msg],
                faults=[dict(node="N10", scheduled_perf_ns=t0, issued_perf_ns=t0, confirmed_perf_ns=t0 + 5_000_000),
                        dict(node="N12", scheduled_perf_ns=t0 + 1_000_000_000, issued_perf_ns=kill_ns, confirmed_perf_ns=kill_ns + 4_000_000)])


def c4_events(t0=1_000_000_000):
    route = ["N1", "N3", "N5", "N7", "N9", "N11", "N12"]
    return [dict(node="N11", event="relay_wait", message_id="m1", benchmark_perf_ns=t0 + 880_000_000, next_node="N12",
                 route=route, ttl=33, hop_index=5),
            dict(node="N11", event="relay_release", message_id="m1", benchmark_perf_ns=t0 + 1_180_000_000),
            dict(node="N11", event="send_attempt", message_id="m1", benchmark_perf_ns=t0 + 1_181_000_000, next_node="N12")]


def fake_cluster():
    return SimpleNamespace(topology=SimpleNamespace(nodes=[SimpleNamespace(id=f"N{i}", port=1000 + i) for i in range(1, 21)]))


def test_c4_kill_inside_hold_and_before_arrival():
    t0 = 1_000_000_000
    spec = dict(kind="second", hold_node="N11", second="N12")
    out = runner.c4_realization(c4_record(t0 + 1_000_000_000, 2000.0), c4_events(), spec, fake_cluster())
    assert out["held"] and out["held_attempt"] == 2 and out["next_node_is_second"]
    assert out["kill_during_hold"] and out["kill_before_arrival"]
    assert out["relay_wait_ms"] == 880.0 and out["relay_release_ms"] == 1180.0 and out["kill_issued_ms"] == 1000.0


def test_c4_kill_after_release_is_reported_not_hidden():
    t0 = 1_000_000_000
    spec = dict(kind="second", hold_node="N11", second="N12")
    out = runner.c4_realization(c4_record(t0 + 1_300_000_000, 1200.0), c4_events(), spec, fake_cluster())
    assert out["held"] and not out["kill_during_hold"] and not out["kill_before_arrival"]


def test_c4_unheld_message_still_reported():
    spec = dict(kind="second", hold_node="N11", second="N12")
    out = runner.c4_realization(c4_record(2_000_000_000, None), [], spec, fake_cluster())
    assert not out["held"] and out["kill_before_arrival"] and out["kill_issued_ms"] == 1000.0


# ---------------------------------------------------------------- real TCP (Windows verification)
@pytest.mark.skipif(not REAL, reason="set EXIT_LINK_ROBUST_REAL_TCP=1")
def test_real_failure_still_cleans_up(tmp_path):
    conditions = {"bad": dict(kind="single", node="N99")}   # kill() of an unknown node raises mid-cell
    cell = dict(condition="bad", block=0, block_index=0, position_in_block=0, method="fixed_retry")
    record = asyncio.run(runner.run_cell(tmp_path / "t000", cell, runner.SETTINGS, conditions))
    assert record["status"] == "failed" and not record["comparable"]
    assert record["cleanup"]["all_owned_processes_exited"] and record["cleanup"]["all_ports_free"]
    assert json.loads((tmp_path / "t000" / "trial.json").read_text(encoding="utf-8"))["status"] == "failed"


@pytest.mark.skipif(not REAL, reason="set EXIT_LINK_ROBUST_REAL_TCP=1")
@pytest.mark.parametrize("method", ["exit_link", "backup_route"])
def test_real_cell_result_fields(tmp_path, method):
    conditions = {"one": dict(kind="single", node="N6")}
    cell = dict(condition="one", block=0, block_index=0, position_in_block=0, method=method)
    record = asyncio.run(runner.run_cell(tmp_path / "t000", cell, runner.SETTINGS, conditions))
    assert record["status"] == "completed", record.get("error")
    assert record["memory_initial"]["source_empty"] and record["cleanup"]["all_ports_free"]
    assert record["faults"][0]["node"] == "N6" and abs(record["faults"][0]["lateness_ms"]) < 100
    for key in ("heartbeat_probes", "control_bytes", "data_bytes", "failed_attempts"):
        assert key in record["cost"]
    assert (record["cost"]["heartbeat_probes"] > 0) == (method == "exit_link")
    for m in record["messages"]:
        assert m["primary_endpoint"] in ("success", "failure", "unknown")
        if m["first_arrival_ms"] is not None:
            assert m["arrived_by_attempt"] == m["attempt_count"] and m["arrived_by_attempt_method"] == "ttl_route_exact"


def test_no_route_decision_is_not_counted_as_an_attempt():
    started = 1_000
    record = dict(scheduled_observation_end_perf_ns=None, comparable=True,
                  messages=[dict(message_id="m", position=0, started_perf_ns=started, ack_received=False,
                                 client_elapsed_ms=400.0, raw_response=None, error=dict(code="no_route"))])
    events = [dict(node="N1", message_id="m", event="robust_attempt", attempt=1, route=runner.PRIMARY, ttl_sent=48,
                   benchmark_perf_ns=started + 1),
              dict(node="N1", message_id="m", event="robust_attempt_result", attempt=1, outcome="connection_failed",
                   benchmark_perf_ns=started + 2),
              dict(node="N1", message_id="m", event="robust_attempt", attempt=2, route=None, route_reason="no_route",
                   benchmark_perf_ns=started + 3)]
    runner.classify_messages(record, events, True, 6000.0)
    m = record["messages"][0]
    assert m["attempt_count"] == 1 and m["failed_attempts"] == 1 and m["no_route_decision"]["decision_attempt"] == 2
    assert m["primary_endpoint"] == "failure" and m["first_attempt_route_is_primary"]


def test_the_real_preregistration_matches_the_code_when_frozen():
    """Guards the freeze: once the real document says FROZEN, any change to the study code,
    settings, conditions or schedule without a new document version fails here."""
    digest, frozen = runner.preregistration()
    assert digest
    if frozen:
        assert runner.document_manifest() == runner.frozen_values()


def test_frozen_requires_an_exact_status_line(tmp_path, monkeypatch):
    doc = tmp_path / "d.md"
    monkeypatch.setattr(runner, "PREREGISTRATION", doc)
    doc.write_text("# t\n\nSTATUS: DRAFT\nchange the line to `STATUS: FROZEN` later\n", encoding="utf-8")
    assert runner.preregistration()[1] is False
    doc.write_text("# t\n\nSTATUS: FROZEN\n", encoding="utf-8")
    assert runner.preregistration()[1] is True


# ---------------------------------------------------------------- freeze, stop rule, main analysis
def test_frozen_manifest_is_parsed_and_compared(tmp_path, monkeypatch):
    doc = tmp_path / "d.md"
    monkeypatch.setattr(runner, "PREREGISTRATION", doc)
    values = runner.frozen_values()
    lines = "\n".join(f"{k}: `{v}`" for k, v in values.items())
    doc.write_text(f"# t\n\nSTATUS: FROZEN\n\n{lines}\n", encoding="utf-8")
    assert runner.document_manifest() == values
    monkeypatch.setattr(runner, "git_state", lambda: dict(commit="abc", dirty_study_files=[]))
    assert runner.check_main_ready()["ready"]
    doc.write_text(f"# t\n\nSTATUS: FROZEN\n\n{lines.replace(values['FROZEN_SCHEDULE_SHA256'], '0' * 64)}\n", encoding="utf-8")
    assert not runner.check_main_ready()["ready"]               # schedule differs from the frozen value
    doc.write_text(f"# t\n\nSTATUS: FROZEN\n\n{lines}\n", encoding="utf-8")
    monkeypatch.setattr(runner, "git_state", lambda: dict(commit="abc", dirty_study_files=[" M src/exit_link_robust/policy.py"]))
    assert not runner.check_main_ready()["ready"]               # uncommitted change to the study code


def test_source_hash_is_line_ending_independent(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_bytes(b"x = 1\r\ny = 2\r\n")
    b.write_bytes(b"x = 1\ny = 2\n")
    assert runner.lf_sha256(a) == runner.lf_sha256(b)


def fake_cell(name, method, block, comparable=True, successes=3, c4=None):
    msgs = [dict(position=p, message_id=f"{name}{method}{block}{p}", primary_endpoint="success" if p < successes else "failure",
                 first_arrival_ms=10.0 if p < successes else None, ack_within_deadline=p < successes,
                 first_attempt_success=p < successes, failed_attempts=0 if p < successes else 4) for p in range(3)]
    cell = dict(condition=name, method=method, block=block, experiment_id=f"{name}-{method}-{block}", status="completed",
                comparable=comparable, messages=msgs, restarts=[],
                cost=dict(heartbeat_probes=4000 if method == "exit_link" else 0, control_bytes=1, data_bytes=1,
                          failed_attempts=0, attempts=3), connects=dict(total=30), heartbeat=dict(false_down=[]))
    if c4 is not None:
        cell["c4"] = c4
    return cell


def write_main(tmp_path, cells, conditions):
    from exit_link.experiments.ten_floor import file_sha256
    d = tmp_path / "ten-floor-robust" / "main"
    completed = {}
    for i, cell in enumerate(cells):
        folder = d / f"t{i:03}"
        folder.mkdir(parents=True)
        (folder / "trial.json").write_text(json.dumps(cell), encoding="utf-8")
        completed[str(i)] = dict(folder=folder.name, experiment_id=cell["experiment_id"], comparable=cell["comparable"],
                                 sha256=file_sha256(folder / "trial.json"))
    plan = dict(stage="main", run_id="r", git_commit="abc", cells_planned=len(cells), schedule_sha256="s",
                preregistration_sha256="p", conditions=conditions, completed=completed, aborted=[], status="completed")
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return d


def test_main_report_keeps_unrealised_and_noncomparable_cells(tmp_path):
    from exit_link_robust import analysis
    realised = dict(held=True, kill_during_hold=True, kill_before_arrival=True, message1_attempt1_on_primary=True)
    unrealised = dict(held=True, kill_during_hold=False, kill_before_arrival=False, message1_attempt1_on_primary=False)
    name = "C4-second-N13"
    cells = []
    for block in range(2):
        for method, s in zip(analysis.METHOD_ORDER, (0, 0, 3, 3)):
            c4 = unrealised if (block == 1 and method == "exit_link") else realised
            cells.append(fake_cell(name, method, block, comparable=not (block == 1 and method == "backup_route"),
                                   successes=s, c4=c4))
    d = write_main(tmp_path, cells, {name: runner.MAIN_CONDITIONS[name]})
    report = analysis.main_report(d, iterations=200)
    cond = report["conditions"][name]
    assert [c["method"] for c in report["noncomparable_cells"]] == ["backup_route"]
    assert cond["blocks"] == dict(total=2, used_for_pairing=1, excluded=[1])
    assert cond["c4"]["exit_link"]["unrealised_cells"] == [1] and cond["c4"]["exit_link"]["attempt1_not_on_primary"] == 1
    assert cond["methods"]["backup_route"]["cells"] == 2 and cond["methods"]["backup_route"]["comparable"] == 1
    assert cond["methods"]["fixed_retry"]["prediction"]["cells_agreeing"] == 2
    assert cond["methods"]["fixed_retry"]["positions"]["0"]["delivery_ms_p50"] == ">6000"


def test_main_report_refuses_pilot_plans(tmp_path):
    from exit_link_robust import analysis
    d = write_main(tmp_path, [fake_cell("C0-normal", "exit_link", 0)], {"C0-normal": runner.MAIN_CONDITIONS["C0-normal"]})
    plan = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    plan["stage"] = "pilot"
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError):
        analysis.main_report(d)


def test_noncomparable_rate_stops_execution(tmp_path, monkeypatch):
    plan = runner.prepare(tmp_path / "ten-floor-robust" / "pilot-x", "pilot")
    d = tmp_path / "ten-floor-robust" / "pilot-x"
    monkeypatch.setattr(runner, "NONCOMPARABLE_STOP", dict(min_completed=3, max_rate=0.10))

    async def fake_run(folder, cell, settings, conditions):
        folder.mkdir(parents=True)
        record = dict(experiment_id=str(folder), status="completed", comparable=False, cleanup=dict(all_owned_processes_exited=True))
        (folder / "trial.json").write_text(json.dumps(record), encoding="utf-8")
        return record

    def fake_compress(folder):
        (Path(folder) / "p").mkdir(parents=True, exist_ok=True)
        (Path(folder) / "p" / "log_manifest.json").write_text("{}", encoding="utf-8")
        return []
    monkeypatch.setattr(runner, "run_cell", fake_run)
    monkeypatch.setattr(runner, "compress_logs", fake_compress)
    result = asyncio.run(runner.execute(d, max_cells=10))
    assert result["status"] == "stopped_noncomparable_rate" and len(result["completed"]) == 3
