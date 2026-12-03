"""Robust study policies: route choice, information access, memory, inference, shared loop."""
import asyncio
import inspect
from types import SimpleNamespace

import pytest

from exit_link.communication.protocol import Ack, ErrorResponse, ReliableSend
from exit_link.topology.loader import load_communication
from exit_link_robust import policy as P

TOPOLOGY = load_communication(profile="10f")
PRIMARY = ("N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20")
BACKUP = ("N1", "N3", "N5", "N7", "N9", "N11", "N13", "N15", "N17", "N19", "N20")


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make_policy(method, pause=0.0):
    return P.RobustPolicy(method=method, primary_route=PRIMARY, backup_route=BACKUP, pause_s=pause)


class Database:
    """Heartbeat stub: every live node advertises its live neighbours as up."""
    def __init__(self, dead, local_id="N1"):
        self.dead, self.local_id = set(dead), local_id

    def fresh(self):
        result = {}
        for node in TOPOLOGY.nodes:
            if node.id in self.dead:
                continue
            links = {}
            for edge in TOPOLOGY.edges:
                for a, b in ((edge.source, edge.target), (edge.target, edge.source)):
                    if a == node.id:
                        links[b] = "down" if b in self.dead else "up"
            result[node.id] = SimpleNamespace(links=links)
        return result


class FakeNode:
    """Source node whose process() walks the route over a set of dead nodes."""
    def __init__(self, dead, heartbeat=False, io_failure=None, timeout_at=None):
        self.node_id, self.topology, self.dead = "N1", TOPOLOGY, set(dead)
        self.heartbeat = SimpleNamespace(database=Database(dead)) if heartbeat else None
        self.io_failure, self.timeout_at = io_failure, timeout_at
        self.events, self.sent = [], []

    def log(self, event, message=None, **fields):
        self.events.append(dict(event=event, **fields))

    async def process(self, message):
        self.sent.append(dict(route=list(message.route), ttl=message.ttl))
        for i, node in enumerate(message.route):
            if node == self.timeout_at:
                return ErrorResponse(node="N1", message_id=message.message_id, code="timeout",
                                     detail=f"TCP established but I/O with {message.route[1]} timed out; delivery may be unknown")
            if node in self.dead:
                return ErrorResponse(node=message.route[i - 1], message_id=message.message_id, code="connection_failed",
                                     detail=f"Cannot establish TCP connection to {node} (timeout)")
            if self.io_failure and node == self.io_failure:
                return ErrorResponse(node=message.route[i - 1], message_id=message.message_id, code="connection_failed",
                                     detail=f"TCP I/O with {node} failed; delivery may be unknown")
        return Ack(message_id=message.message_id, source=message.destination, destination=message.source,
                   route=message.route)


def request():
    return ReliableSend(source="N1", destination="N20", payload="x" * 256, ttl=48, initial_route=list(PRIMARY), max_retries=3)


def deliver(method, node, memory=None):
    memory = memory or P.SourceMemory(6.0)
    return asyncio.run(P.deliver_robust(node, request(), make_policy(method), memory)), memory


# ---------------------------------------------------------------- route choice
def test_fixed_always_primary():
    result, _ = deliver("fixed_retry", FakeNode({"N10"}))
    assert [a.route for a in result.attempts] == [list(PRIMARY)] * 4
    assert not result.success and result.error.code == "retry_exhausted"


def test_backup_switches_after_its_own_failure_and_remembers_within_the_cell():
    node = FakeNode({"N10"})
    result, memory = deliver("backup_route", node)
    assert [a.route for a in result.attempts] == [list(PRIMARY), list(BACKUP)] and result.success
    second, _ = deliver("backup_route", node, memory)        # message 2, same cell memory
    assert [a.route for a in second.attempts] == [list(BACKUP)]


def test_backup_memory_order_expiry_and_clear():
    clock = Clock()
    memory, policy = P.SourceMemory(6.0, clock), make_policy("backup_route")
    assert P.route_backup(policy, memory)[0] == list(PRIMARY)
    memory.mark_route_failed(PRIMARY)
    assert P.route_backup(policy, memory)[0] == list(BACKUP)
    clock.t += 1
    memory.mark_route_failed(BACKUP)                          # both failed: older failure first
    route, reason = P.route_backup(policy, memory)
    assert route == list(PRIMARY) and reason == "primary_least_recently_failed"
    clock.t += 5.0                                            # P marked 6.0 s ago -> expired
    assert P.route_backup(policy, memory) == (list(PRIMARY), "primary")
    memory.clear_route(BACKUP)
    assert memory.failed_routes() == {}


def test_backup_two_routes_dead_exhausts():
    result, _ = deliver("backup_route", FakeNode({"N10", "N13"}))
    assert [a.route for a in result.attempts] == [list(PRIMARY), list(BACKUP), list(PRIMARY), list(BACKUP)]
    assert result.error.code == "retry_exhausted"


def test_reactive_excludes_the_unreachable_node_and_recomputes():
    result, memory = deliver("reactive_reroute", FakeNode({"N10"}))
    assert result.success and len(result.attempts) == 2
    assert "N10" not in result.attempts[1].route and memory.excluded_nodes() == {"N10"}


def test_reactive_both_risers_needs_attempts_but_succeeds():
    result, memory = deliver("reactive_reroute", FakeNode({"N10", "N13"}))
    assert result.success and len(result.attempts) <= 4 and memory.excluded_nodes() <= {"N10", "N13"}


def test_reactive_cut_returns_no_route_without_guessing():
    result, memory = deliver("reactive_reroute", FakeNode({"N9", "N10"}))
    assert not result.success and result.error.code == "no_route"
    assert memory.excluded_nodes() == {"N9", "N10"}


@pytest.mark.parametrize("code,detail,kind", [
    ("connection_failed", "Cannot establish TCP connection to N10 (timeout)", "node"),
    ("connection_failed", "TCP I/O with N10 failed; delivery may be unknown", "link"),
    ("invalid_response", "Invalid response from N10", "link"),
    ("timeout", "TCP established but I/O with N10 timed out; delivery may be unknown", "none"),
    ("connection_failed", "Cannot establish TCP connection to N12 (timeout)", "link"),  # names another node
])
def test_reactive_inference_never_guesses(code, detail, kind):
    response = ErrorResponse(node="N8", code=code, detail=detail)
    assert P.reactive_inference(response, list(PRIMARY))["kind"] == kind


def test_reactive_inference_off_route_reporter():
    assert P.reactive_inference(ErrorResponse(node="N7", code="connection_failed",
                                              detail="Cannot establish TCP connection to N10 (x)"), list(PRIMARY))["kind"] == "none"


def test_reactive_timeout_excludes_nothing_and_retries_same_route():
    result, memory = deliver("reactive_reroute", FakeNode(set(), timeout_at="N2"))
    assert memory.excluded_nodes() == set() and memory.excluded_links() == set()
    assert all(a.route == list(PRIMARY) for a in result.attempts)


def test_reactive_io_failure_excludes_only_the_link():
    result, memory = deliver("reactive_reroute", FakeNode(set(), io_failure="N10"))
    assert memory.excluded_nodes() == set()                      # node state unknown: never excluded
    assert frozenset(("N8", "N10")) in memory.excluded_links()
    assert all(len(link) == 2 for link in memory.excluded_links())


def test_exit_uses_heartbeat_state_before_any_failure():
    result, _ = deliver("exit_link", FakeNode({"N10"}, heartbeat=True))
    assert result.success and len(result.attempts) == 1 and "N10" not in result.attempts[0].route


def test_exit_unchanged_first_attempt_when_state_is_clean():
    node = FakeNode(set(), heartbeat=True)
    result, _ = deliver("exit_link", node)
    assert result.attempts[0].route == list(PRIMARY)


# ---------------------------------------------------------------- information access
def test_non_exit_route_functions_cannot_receive_heartbeat_state():
    for function in (P.route_fixed, P.route_backup, P.route_reactive):
        assert "database" not in inspect.signature(function).parameters


@pytest.mark.parametrize("method", ["fixed_retry", "backup_route", "reactive_reroute"])
def test_non_exit_methods_refuse_to_run_with_a_heartbeat(method):
    result, _ = deliver(method, FakeNode(set(), heartbeat=True))
    assert result.error.code == "information_leak" and not result.attempts


def test_exit_refuses_without_heartbeat():
    result, _ = deliver("exit_link", FakeNode(set()))
    assert result.error.code == "resilience_disabled"


# ---------------------------------------------------------------- shared budget
@pytest.mark.parametrize("method", P.METHODS)
def test_identical_budget_ttl_reservation_and_pause(method):
    node = FakeNode({"N9", "N10"}, heartbeat=method == "exit_link")
    memory = P.SourceMemory(6.0)
    policy = P.RobustPolicy(method=method, primary_route=PRIMARY, backup_route=BACKUP, pause_s=0.01)
    result = asyncio.run(P.deliver_robust(node, request(), policy, memory))
    ttls = [s["ttl"] for s in node.sent]
    assert ttls == [48 - 10 * i for i in range(len(ttls))] and len(ttls) <= 4
    waits = next(e for e in node.events if e["event"] == "delivery_result")["pre_retry_waits"]
    assert all(w["kind"] == "equal_pause" and w["limit_ms"] == 10.0 for w in waits)
    assert len(waits) in (max(0, len(result.attempts) - 1), len(result.attempts))  # +1 when the next route is "no_route"


def test_policy_rejects_overlapping_backup():
    with pytest.raises(ValueError):
        P.RobustPolicy(method="backup_route", primary_route=PRIMARY, backup_route=PRIMARY)


def test_backup_least_recently_failed_is_defined_within_one_clock_tick():
    clock = Clock()                                   # the clock never advances (Windows ~15.6 ms tick)
    memory, policy = P.SourceMemory(6.0, clock), make_policy("backup_route")
    memory.mark_route_failed(PRIMARY)
    memory.mark_route_failed(BACKUP)
    assert P.route_backup(policy, memory) == (list(PRIMARY), "primary_least_recently_failed")
    memory.mark_route_failed(PRIMARY)
    assert P.route_backup(policy, memory) == (list(BACKUP), "backup_least_recently_failed")
