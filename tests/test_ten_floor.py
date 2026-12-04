"""Stage 4: ten_floor_v1 runner, 10f retry policies and ACK/arrival classification.

Policy and classification tests use synthetic nodes; the real-TCP cell runs only when
EXIT_LINK_10F_REAL_TCP=1 (Windows verification). The 3f fair_retry study is unchanged.
"""
import asyncio
import itertools
import json
import os
import time
from types import SimpleNamespace

import networkx as nx
import pytest

from exit_link.communication import protocol
from exit_link.experiments import fair_retry, node_10f, retry_10f, ten_floor
from exit_link.experiments.fixed_retry import RETRIABLE as FIXED_RETRIABLE
from exit_link.experiments.retry_10f import Policy10f, deliver_10f
from exit_link.simulation.processes import ClusterSettings
from exit_link.topology.graphs import build_communication_graph
from exit_link.topology.loader import load_communication

TOPOLOGY = load_communication(profile="10f")
ROUTE = ten_floor.INITIAL_ROUTE


# ---------------------------------------------------------------- settings separation
def test_10f_settings_are_separate_from_the_3f_study():
    s = ten_floor.SETTINGS
    assert (s["ttl"], s["max_retries"], s["relay_delay_seconds"], s["heartbeat"]["state_ttl_seconds"]) == (48, 3, 0.0, 6)
    assert s["profile"] == "10f" and s["source"] == "N1" and s["destination"] == "N20" and len(ROUTE) - 1 == 10
    # 3f study settings keep their verified values.
    assert (fair_retry.SETTINGS["ttl"], fair_retry.SETTINGS["relay_delay_seconds"], fair_retry.SETTINGS["state_ttl_seconds"]) == (16, 0.2, 3)
    assert fair_retry.PROTOCOL != ten_floor.PROTOCOL and fair_retry.PURPOSE != ten_floor.PURPOSE
    assert ClusterSettings().arguments()[-2:] == ["--state-ttl", "3"]  # default command unchanged


def test_cluster_settings_per_method():
    exit_link, fixed = ten_floor.cluster_settings("exit_link"), ten_floor.cluster_settings("fixed_retry")
    assert "--heartbeat-persistent" in exit_link.arguments() and "--heartbeat-persistent" not in fixed.arguments()
    for settings, method in ((exit_link, "exit_link"), (fixed, "fixed_retry")):
        args = settings.arguments()
        assert args[args.index("--state-ttl") + 1] == "6"
        assert args[args.index("--connect-timeout") + 1] == "0.3"  # fixed after the stage-5 pilot, both methods
        policy = json.loads(args[args.index("--policy-10f") + 1])
        assert policy["method"] == method and policy["deadline_s"] == 6.0 and policy["attempt_reserve_s"] == 1.5
    custom = json.loads(json.dumps(ten_floor.SETTINGS))
    custom["connect_timeout_seconds"] = 0.3
    args = ten_floor.cluster_settings("exit_link", custom).arguments()
    assert args[args.index("--connect-timeout") + 1] == "0.3"


def test_launcher_consumes_the_policy_argument():
    argv = ["x", "node", "--id", "N1", "--policy-10f", '{"method": "exit_link"}', "--resilient"]
    assert node_10f.take_policy(argv) == {"method": "exit_link"}
    assert argv == ["x", "node", "--id", "N1", "--resilient"]


# ---------------------------------------------------------------- TTL budget
def test_ttl_48_covers_four_attempts_and_ttl_16_only_one():
    graph = build_communication_graph(TOPOLOGY)
    inner = [n for n in graph if n not in ("N1", "N20")]
    worst = 0
    for count in (0, 1, 2):
        for failed in itertools.combinations(inner, count):
            reduced = graph.copy()
            reduced.remove_nodes_from(failed)
            if nx.has_path(reduced, "N1", "N20"):
                worst = max(worst, nx.shortest_path_length(reduced, "N1", "N20"))
    assert worst == 12
    first = len(ROUTE) - 1
    assert first + 3 * worst <= 48          # max_retries=3 always fits for <= 2 node failures
    assert first + first > 16               # TTL 16: no second 10-hop attempt


# ---------------------------------------------------------------- retry policies
class Database:
    """Fresh link state for the 10f ladder; links of `down` nodes report down."""
    def __init__(self):
        self.down = set()
        self.local_id = "N1"

    def fresh(self):
        links = {n.id: {} for n in TOPOLOGY.nodes if n.id not in self.down}
        for e in TOPOLOGY.edges:
            for a, b in ((e.source, e.target), (e.target, e.source)):
                if a in links:
                    links[a][b] = "down" if b in self.down else "up"
        return {k: SimpleNamespace(links=v) for k, v in links.items()}


def fake_node(script, heartbeat=True, database=None, delay=0.0):
    seen = []

    async def process(message):
        seen.append(list(message.route))
        if delay:
            await asyncio.sleep(delay)
        kind = script[min(len(seen), len(script)) - 1]
        if callable(kind):
            kind = kind(message)
        if kind == "ack":
            return protocol.Ack(message_id=message.message_id, source=message.destination, destination=message.source,
                                route=message.route)
        code, reporter = kind
        return protocol.ErrorResponse(node=reporter, message_id=message.message_id, code=code, detail="unit")
    logs = []
    node = SimpleNamespace(node_id="N1", nodes={n.id: n for n in TOPOLOGY.nodes}, topology=TOPOLOGY,
                           heartbeat=SimpleNamespace(database=database or Database()) if heartbeat else None,
                           log=lambda event, **fields: logs.append((event, fields)), process=process)
    return node, seen, logs


def send(ttl=48, max_retries=3):
    return protocol.ReliableSend(source="N1", destination="N20", payload="x", ttl=ttl, initial_route=ROUTE,
                                 max_retries=max_retries)


def run(node, request, **policy):
    return asyncio.run(deliver_10f(node, request, Policy10f(**policy)))


def test_retriable_codes_match_the_shared_set():
    assert retry_10f.RETRIABLE == FIXED_RETRIABLE  # fixed_retry's set is itself tested equal to reliable.py


def test_exit_link_excludes_only_an_exactly_located_link():
    node, seen, logs = fake_node([("connection_failed", "N8"), "ack"])
    result = run(node, send(), method="exit_link", settle_s=0.05)
    assert result.success and len(seen) == 2
    assert not any(a == "N8" and b == "N10" for a, b in zip(seen[1], seen[1][1:]))
    retry = next(f for e, f in logs if e == "retry_scheduled")
    assert retry["failure_location"] == "exact_link" and retry["failed_link"] == ["N8", "N10"] and retry["excluded"]


def test_exit_link_timeout_at_the_source_never_names_a_link():
    node, seen, logs = fake_node([("timeout", "N1"), "ack"])
    started = time.perf_counter()
    result = run(node, send(), method="exit_link", settle_s=0.2)
    assert result.success
    assert seen[1] == ROUTE                              # nothing excluded: the initial route is still available
    assert time.perf_counter() - started >= 0.17            # bounded wait (30 ms Windows clock slack) for fresh Heartbeat state
    retry = next(f for e, f in logs if e == "retry_scheduled")
    assert retry["failure_location"] == "unknown_downstream" and retry["failed_link"] is None and not retry["excluded"]
    result_log = next(f for e, f in logs if e == "delivery_result")
    assert result_log["pre_retry_waits"][0]["state_changed"] is False


def test_exit_link_reroutes_once_heartbeat_reports_the_failure():
    database = Database()

    def fail_then_mark(message):
        database.down.add("N10")  # Heartbeat confirms N10 while the attempt times out
        return ("timeout", "N1")
    node, seen, logs = fake_node([fail_then_mark, "ack"], database=database)
    started = time.perf_counter()
    result = run(node, send(), method="exit_link", settle_s=0.5)
    assert result.success and "N10" not in seen[1]
    assert time.perf_counter() - started < 0.4              # state already changed: no full wait
    assert next(f for e, f in logs if e == "delivery_result")["pre_retry_waits"][0]["state_changed"] is True


def test_fixed_retry_reuses_the_initial_route_without_heartbeat():
    node, seen, _ = fake_node([("connection_failed", "N8")], heartbeat=False)
    result = run(node, send(), method="fixed_retry")
    assert not result.success and result.error.code == "retry_exhausted"
    assert seen == [ROUTE] * 4 and result.ttl_remaining == 48 - 40


def test_both_methods_share_the_deadline_and_ttl_budgets():
    for method, heartbeat in (("fixed_retry", False), ("exit_link", True)):
        node, seen, _ = fake_node([("timeout", "N1")], heartbeat=heartbeat, delay=0.3)
        result = run(node, send(), method=method, deadline_s=1.0, attempt_reserve_s=0.5, settle_s=0.05)
        assert result.error.code == "deadline_exceeded" and len(seen) == 2, method
        node, seen, _ = fake_node([("timeout", "N1")], heartbeat=heartbeat)
        result = run(node, send(ttl=16), method=method, settle_s=0.0)
        assert result.error.code == "ttl_expired" and len(seen) == 1, method


def test_policy_validation():
    with pytest.raises(ValueError):
        Policy10f(method="exit_link_v2")
    with pytest.raises(ValueError):
        Policy10f(method="exit_link", deadline_s=1, attempt_reserve_s=1)


# ---------------------------------------------------------------- classification
def row(ack=False, duplicate=False, attempts=1):
    tries = [dict(number=i + 1, route=ROUTE, outcome="timeout", duration_ms=1.0) for i in range(attempts)]
    if ack:
        tries[-1]["outcome"] = "ack"
    raw = dict(attempts=tries, ack=dict(duplicate=duplicate) if ack else None, elapsed_ms=100.0, success=ack)
    return dict(message_id="m", ack_received=ack, raw_response=raw, started_perf_ns=0, client_elapsed_ms=100.0)


SOON, LATE, AFTER, CUT = 500_000_000, 7_000_000_000, 10_000_000_000, 9_000_000_000  # ns from send start


def arrival(at, route=ROUTE):
    return dict(event="received", message_id="m", benchmark_perf_ns=at, route=route)


@pytest.mark.parametrize("message, events, observable, outcome, observation", [
    (row(ack=True), [arrival(SOON)], True, "success_fresh_ack", "observed"),
    (row(ack=True, duplicate=True, attempts=2), [arrival(SOON)], True, "success_duplicate_ack", "observed"),
    (row(), [arrival(SOON)], True, "delivered_without_sender_ack", "observed"),
    (row(), [], True, "not_delivered", "not_observed"),
    (row(), [], False, "delivery_unknown", "unobservable"),
    (row(), [arrival(LATE)], True, "arrived_late", "observed_late"),
    (row(), [arrival(AFTER)], True, "arrived_late", "observed_after_window"),
])
def test_arrival_and_ack_are_recorded_independently(message, events, observable, outcome, observation):
    result = ten_floor.classify_message(message, events, cutoff=CUT, destination_observable=observable)
    assert result["outcome"] == outcome and result["destination_observation"] == observation
    expected_primary = "success" if observation == "observed" else "unknown" if observation == "unobservable" else "failure"
    assert result["primary_endpoint"] == expected_primary


def test_duplicate_ack_is_not_a_new_delivery_through_the_retry_route():
    result = ten_floor.classify_message(row(ack=True, duplicate=True, attempts=2), [arrival(SOON)], CUT, True)
    assert result["ack_attempt"] == 2 and result["ack_duplicate"] and not result["new_delivery_via_retry"]
    fresh = ten_floor.classify_message(row(ack=True, attempts=2), [arrival(SOON)], CUT, True)
    assert fresh["new_delivery_via_retry"] and fresh["outcome"] == "success_fresh_ack"


# ---------------------------------------------------------------- plans and output safety
def test_pilot_plan_is_paired_and_never_main(tmp_path):
    plan = ten_floor.prepare(tmp_path / "ten-floor" / "p1", repetitions=2)
    assert plan["protocol_version"] == "ten_floor_v1" and plan["stage"] == "pilot"
    assert (plan["building_id"], plan["topology_id"]) == ("SYNTHETIC_BUILDING_10F", "SYNTHETIC_NETWORK_10F")
    assert len(plan["schedule"]) == 8 * 2 * 2
    pairs = {}
    for cell in plan["schedule"]:
        pairs.setdefault((cell["condition"], cell["fault_timing"], cell["repetition"]), []).append(cell["method"])
    assert all(sorted(m) == sorted(retry_10f.METHODS) for m in pairs.values())
    with pytest.raises(ValueError):
        ten_floor.prepare(tmp_path / "ten-floor" / "p2", stage="main")


def test_output_never_mixes_with_3f_studies(tmp_path):
    with pytest.raises(ValueError):
        ten_floor.check_output(tmp_path / "fair-retry" / "x")
    study = tmp_path / "study"
    study.mkdir()
    (study / "plan.json").write_text(json.dumps({"protocol_version": "fair_retry_v1"}), encoding="utf-8")
    with pytest.raises(ValueError):
        ten_floor.check_output(study / "nested")
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        ten_floor.check_output(existing)


# ---------------------------------------------------------------- real TCP (Windows verification)
@pytest.mark.skipif(os.environ.get("EXIT_LINK_10F_REAL_TCP") != "1",
                    reason="set EXIT_LINK_10F_REAL_TCP=1 to start 20 real node processes")
def test_real_tcp_normal_cell_both_methods(tmp_path):
    for method in retry_10f.METHODS:
        cell = asyncio.run(ten_floor.run_cell(tmp_path / method, dict(condition="normal", fault_timing="none",
                                                                       method=method, repetition=0)))
        assert cell["status"] == "completed" and cell["cleanup"]["all_owned_processes_exited"], cell.get("error")
        assert [m["outcome"] for m in cell["messages"]] == ["success_fresh_ack"] * 3
        assert cell["heartbeat"]["false_down"] == []


# ---------------------------------------------------------------- opt-in connect timeout (default unchanged)
def test_connect_timeout_is_opt_in_and_validated(tmp_path):
    from exit_link.communication.node import TCPNode
    assert ClusterSettings().connect_timeout is None and "--connect-timeout" not in ClusterSettings().arguments()
    with pytest.raises(ValueError):
        ClusterSettings(connect_timeout=2.0)  # above the 1.5 s hop timeout
    assert TCPNode("N1", TOPOLOGY, timeout=1.5, guidance_state=tmp_path / "g.json").connect_timeout is None
    with pytest.raises(ValueError):
        TCPNode("N1", TOPOLOGY, timeout=1.5, connect_timeout=2.0, guidance_state=tmp_path / "h.json")


def test_exchange_uses_the_connect_limit_only_when_given(monkeypatch):
    async def never_connects(host, port):
        await asyncio.sleep(10)
    monkeypatch.setattr(protocol.asyncio, "open_connection", never_connects)
    request = protocol.StatusRequest()

    async def elapsed(**kwargs):
        started = time.perf_counter()
        with pytest.raises(protocol.ConnectionFailed):
            await protocol.exchange("127.0.0.1", 9, request, **kwargs)
        return time.perf_counter() - started
    assert asyncio.run(elapsed(timeout=0.3)) >= 0.27                       # default: the single timeout
    assert asyncio.run(elapsed(timeout=5, connect_timeout=0.05)) < 1.0      # opt-in: the connect limit


# ---------------------------------------------------------------- stage 5: A (deadline), B (waits), C (hold)
# Timing assertions use perf_counter; asyncio sleeps follow time.monotonic, whose Windows
# resolution is ~15.6 ms, so lower bounds carry a 30 ms slack.
def test_client_outwaits_the_delivery_deadline_and_window_covers_it():
    s = ten_floor.SETTINGS
    assert s["client_timeout_seconds"] == 7.5 and s["retry_policy"]["shared"]["deadline_seconds"] == 6.0
    assert s["observation_window_seconds"] == 9
    ten_floor.validate_settings(s)
    bad = json.loads(json.dumps(s))
    bad["client_timeout_seconds"] = 6
    with pytest.raises(ValueError):
        ten_floor.validate_settings(bad)


def test_running_attempt_is_cut_at_the_deadline_and_every_attempt_is_reported():
    """Regression for the stage-4 cell where the client gave up first and the attempts were lost:
    the source now always answers by the deadline, before the client's longer limit."""
    for method, heartbeat in (("fixed_retry", False), ("exit_link", True)):
        node, seen, logs = fake_node([("timeout", "N1"), "ack"], heartbeat=heartbeat, delay=0.7)
        started = time.perf_counter()
        result = run(node, send(), method=method, deadline_s=1.0, attempt_reserve_s=0.2, settle_s=0.0)
        elapsed = time.perf_counter() - started
        assert elapsed < 1.15, method                      # well before a 1.0 + 1.5 s client limit
        assert result.error.code == "deadline_exceeded" and not result.success
        assert [a.outcome for a in result.attempts] == ["timeout", "deadline_cut"], method
        assert next(f for e, f in logs if e == "delivery_result")["attempts"][-1]["outcome"] == "deadline_cut"


def test_ack_after_the_deadline_is_never_a_success():
    message = row(ack=True)
    message["raw_response"]["elapsed_ms"] = 6200.0
    result = ten_floor.classify_message(message, [arrival(SOON)], CUT, True, deadline_ms=6000)
    assert result["ack_after_deadline"] and not result["ack_within_deadline"]
    assert result["outcome"] == "delivered_without_sender_ack"
    message["raw_response"]["elapsed_ms"] = 900.0
    assert ten_floor.classify_message(message, [arrival(SOON)], CUT, True)["outcome"] == "success_fresh_ack"
    message["client_elapsed_ms"] = 6100.0  # the source succeeded in time but the client got it after 6 s
    assert not ten_floor.classify_message(message, [arrival(SOON)], CUT, True)["ack_within_deadline"]


def test_equal_pause_mode_gives_both_methods_the_same_wait():
    database = Database()

    def fail_then_mark(message):
        database.down.add("N10")
        return ("timeout", "N1")
    for method, heartbeat in (("fixed_retry", False), ("exit_link", True)):
        node, seen, logs = fake_node([fail_then_mark, "ack"], heartbeat=heartbeat, database=database)
        started = time.perf_counter()
        run(node, send(), method=method, wait_mode="equal_pause", equal_pause_s=0.3)
        waits = next(f for e, f in logs if e == "delivery_result")["pre_retry_waits"]
        assert waits[0]["kind"] == "equal_pause" and waits[0]["waited_ms"] >= 299, method
        assert time.perf_counter() - started >= 0.27  # exit_link does not leave early (30 ms Windows clock slack) on changed state
        database.down.clear()
    with pytest.raises(ValueError):
        Policy10f(method="exit_link", wait_mode="random")


def test_baseline_waits_are_recorded_as_information_gathering():
    node, _, logs = fake_node([("timeout", "N1"), "ack"], heartbeat=False)
    run(node, send(), method="fixed_retry")
    assert next(f for e, f in logs if e == "delivery_result")["pre_retry_waits"] == []  # immediate, as in 3f
    node, _, logs = fake_node([("timeout", "N1"), "ack"])
    run(node, send(), method="exit_link", settle_s=0.05)
    assert next(f for e, f in logs if e == "delivery_result")["pre_retry_waits"][0]["kind"] == "heartbeat_settle"


def test_first_transmission_hold_delays_only_the_first_relay():
    events = []

    class Node:
        node_id, relay_delay = "N8", 0.05

        async def deliver_or_forward(self, message):
            return message.payload

        def log(self, event, message, **fields):
            events.append((event, message.payload, fields))

    node_10f.patch_first_transmission(Node)
    node = Node()

    def message(payload):
        return protocol.Message(source="N1", destination="N20", payload=payload, route=ROUTE, ttl=48, hop_index=4, from_node="N6")

    async def flow():
        started = time.perf_counter()
        await node.deliver_or_forward(message("first"))
        first = time.perf_counter() - started
        started = time.perf_counter()
        await node.deliver_or_forward(message("retry"))
        return first, time.perf_counter() - started
    first, second = asyncio.run(flow())
    assert first >= 0.035 and second < 0.03
    assert [(e, p) for e, p, _ in events] == [("relay_wait", "first")]
    assert events[0][2]["hold_mode"] == "first_transmission" and node.relay_delay == 0


def test_hold_mode_and_wait_mode_reach_the_launcher_arguments():
    custom = json.loads(json.dumps(ten_floor.SETTINGS))
    custom["inflight_hold"]["mode"] = "persistent"
    custom["retry_policy"]["shared"]["wait_mode"] = "equal_pause"
    args = ten_floor.cluster_settings("fixed_retry", custom).arguments()
    assert json.loads(args[args.index("--hold-10f") + 1]) == {"mode": "persistent"}
    assert json.loads(args[args.index("--policy-10f") + 1])["wait_mode"] == "equal_pause"
    argv = ["x", "node", "--hold-10f", '{"mode": "persistent"}', "--id", "N1"]
    assert node_10f.take(argv, node_10f.HOLD_FLAG, required=False) == {"mode": "persistent"} and "--hold-10f" not in argv
