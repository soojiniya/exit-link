"""10f LIVE readiness (api/live_readiness.py): a slow or refused status reply is retried within the
same 15 s limit; exited processes, malformed replies and the limit itself still fail.

The scripted tests replace only ``get_status`` and the node processes. The real-TCP tests
(EXIT_LINK_10F_REAL_TCP=1) start the 20 owned 10f nodes through the API and inject faults at
the status query; they read or write no study data.
"""
import asyncio
import os
import socket
import time
from types import SimpleNamespace

import pytest

from exit_link.api import live_readiness
from exit_link.api.live_readiness import LiveTenFloorCluster, ReadinessError, ReadinessTimeout
from exit_link.communication.protocol import ConnectionFailed, ProtocolError
from exit_link.topology.loader import load_communication


class Proc:
    def __init__(self, code=None):
        self.returncode = code

    def poll(self):
        return self.returncode


def up(count):
    return SimpleNamespace(advertisements=[SimpleNamespace(links={"x": "up"}) for _ in range(count)])


def scripted_cluster(tmp_path):
    cluster = LiveTenFloorCluster.__new__(LiveTenFloorCluster)
    cluster.topology = load_communication(profile="10f")
    cluster.directory = tmp_path
    cluster.processes = {node.id: Proc() for node in cluster.topology.nodes}
    return cluster


def install(monkeypatch, script):
    """script(node_id, call_number) -> status object or an exception to raise."""
    calls = []

    async def fake_get_status(topology, node_id, timeout=5):
        calls.append((node_id, timeout))
        result = script(node_id, sum(1 for item in calls if item[0] == node_id))
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(live_readiness, "get_status", fake_get_status)
    return calls


def test_one_status_timeout_is_retried_and_start_continues(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    calls = install(monkeypatch, lambda node, n: TimeoutError() if (node, n) == ("N8", 1) else up(20))
    asyncio.run(cluster.wait_ready())
    report = cluster.readiness_report
    assert report["outcome"] == "ready" and report["ready_nodes"] == 20
    assert report["transient_errors"] == 1 and report["transient_errors_by_node"] == {"N8": 1}
    assert all(timeout <= live_readiness.STATUS_TIMEOUT for _, timeout in calls)  # per-query limit unchanged (1 s)
    assert (tmp_path / "readiness.json").is_file()


def test_one_connection_failure_is_retried(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    refused = ConnectionFailed("127.0.0.1", 1, ConnectionRefusedError(10061, "refused"))
    install(monkeypatch, lambda node, n: refused if (node, n) == ("N3", 1) else up(20))
    asyncio.run(cluster.wait_ready())
    assert cluster.readiness_report["transient_errors_by_node"] == {"N3": 1}


def test_limit_still_ends_readiness_with_a_clear_error(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    calls = install(monkeypatch, lambda node, n: TimeoutError() if node == "N8" else up(20))
    started = time.monotonic()
    with pytest.raises(ReadinessTimeout) as caught:
        asyncio.run(cluster.wait_ready(timeout=0.6))
    elapsed = time.monotonic() - started
    assert 0.6 <= elapsed < 1.2  # no wait beyond the limit, no endless retry
    report = caught.value.report
    assert report["node"] == "N8" and report["phase"] == "readiness: status query"
    assert report["error_type"] == "TimeoutError" and report["ready_nodes"] == 19 and report["total_nodes"] == 20
    assert report["remaining_s"] == 0 and report["node_attempts"] >= 2
    message = str(caught.value)
    for text in ("20-node link state did not converge within 0.6 s", "node: N8", "TimeoutError (no message)",
                 "ready 19/20", "attempts", "elapsed"):
        assert text in message
    # fixed retry pause: at most one pass per RETRY_INTERVAL while N8 keeps failing
    assert len(calls) <= 20 * (int(0.6 / live_readiness.RETRY_INTERVAL) + 2)
    assert isinstance(caught.value, TimeoutError)  # still a TimeoutError for existing callers


def test_exited_process_fails_at_once(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    cluster.processes["N10"] = Proc(1)
    install(monkeypatch, lambda node, n: up(20))
    started = time.monotonic()
    with pytest.raises(ReadinessError) as caught:
        asyncio.run(cluster.wait_ready())
    assert time.monotonic() - started < 1
    assert not isinstance(caught.value, TimeoutError)
    assert str(caught.value).startswith("Node exited during readiness: N10")
    assert caught.value.report["phase"] == "readiness: node process check" and caught.value.report["ready_nodes"] == 9


def test_malformed_reply_is_not_retried(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    install(monkeypatch, lambda node, n: ProtocolError("Unexpected status response") if node == "N4" else up(20))
    with pytest.raises(ReadinessError) as caught:
        asyncio.run(cluster.wait_ready())
    assert "N4" in str(caught.value) and caught.value.report["error_type"] == "ProtocolError"


def test_partial_convergence_reports_ready_count(tmp_path, monkeypatch):
    cluster = scripted_cluster(tmp_path)
    install(monkeypatch, lambda node, n: up(19) if node == "N20" else up(20))
    with pytest.raises(ReadinessTimeout) as caught:
        asyncio.run(cluster.wait_ready(timeout=0.3))
    report = caught.value.report
    assert report["phase"] == "readiness: link-state convergence" and report["node"] == "N20"
    assert report["ready_nodes"] == 19 and report["not_ready"] == ["N20"] and report["error_type"] is None


def test_scope_10f_live_only_3f_and_study_unchanged(tmp_path):
    from exit_link.api.runtime import Backend
    from exit_link.experiments.ten_floor import TenFloorCluster
    from exit_link.simulation.processes import LocalCluster
    # the shared rule used by every 3f path and by the 10f study runner is untouched
    assert TenFloorCluster.wait_ready is LocalCluster.wait_ready
    assert LiveTenFloorCluster.wait_ready is not LocalCluster.wait_ready
    three = Backend.new_cluster(SimpleNamespace(settings=SimpleNamespace(profile="3f")), tmp_path / "a")
    assert type(three) is LocalCluster
    live = Backend.new_cluster(SimpleNamespace(settings=SimpleNamespace(profile="10f")), tmp_path / "b")
    study = TenFloorCluster(tmp_path / "c", "exit_link")
    assert type(live) is LiveTenFloorCluster
    # same node module, settings, relay delays and topology as the study cluster (only readiness differs)
    assert live.node_module == study.node_module and live.settings == study.settings
    assert live.settings.arguments() == study.settings.arguments()
    assert live.base_relay_delay == study.base_relay_delay and live.relay_delays == study.relay_delays
    assert [n.id for n in live.topology.nodes] == [n.id for n in study.topology.nodes]


# ------------------------------------------------------------------ real TCP through the API
REAL = pytest.mark.skipif(os.environ.get("EXIT_LINK_10F_REAL_TCP") != "1",
                          reason="set EXIT_LINK_10F_REAL_TCP=1 to start 20 real node processes")


def api_client(tmp_path):
    from fastapi.testclient import TestClient
    from exit_link.api.security import ApiSettings
    from exit_link.main import create_app
    token = "live-readiness-test-token-" + "x" * 32
    app = create_app(ApiSettings(control_token=token, monitor_enabled=False, artifact_directory=tmp_path,
                                 profile="10f", experiments_enabled=True))
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)), {"X-Exit-Link-Token": token}, app


def wrap_status(monkeypatch, before):
    """Real get_status, with `before(topology, node_id, call_number)` run first (fault injection)."""
    real = live_readiness.get_status
    seen = {"topology": None, "calls": {}}

    async def injected(topology, node_id, timeout=5):
        seen["topology"] = topology
        number = seen["calls"][node_id] = seen["calls"].get(node_id, 0) + 1
        await before(topology, node_id, number)
        return await real(topology, node_id, timeout=timeout)

    monkeypatch.setattr(live_readiness, "get_status", injected)
    return seen


def port_closed(port):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) != 0


@REAL
def test_real_tcp_slow_status_reply_is_retried(tmp_path, monkeypatch):
    async def slow_once(topology, node_id, number):
        if node_id == "N8" and number == 1:
            await asyncio.sleep(1.0)  # the 1 s status limit runs out, as in the 2026-12-02 failure
            raise TimeoutError()

    wrap_status(monkeypatch, slow_once)
    client, headers, app = api_client(tmp_path)
    with client:
        started = client.post("/api/v1/experiment", headers=headers)
        try:
            assert started.status_code == 200, started.text
            assert sum(n["running"] for n in started.json()["nodes"]) == 20
            report = app.state.backend.cluster.readiness_report
            assert report["outcome"] == "ready" and report["transient_errors_by_node"] == {"N8": 1}
        finally:
            assert client.delete("/api/v1/experiment", headers=headers).status_code == 200


@REAL
def test_real_tcp_exited_node_fails_and_everything_is_released(tmp_path, monkeypatch):
    owned = {}

    async def kill_n10(topology, node_id, number):
        if not owned:
            cluster = app.state.backend.cluster
            owned.update(processes=dict(cluster.processes), ports=[n.port for n in cluster.topology.nodes])
            cluster.processes["N10"].kill()
            cluster.processes["N10"].wait(timeout=5)

    wrap_status(monkeypatch, kill_n10)
    client, headers, app = api_client(tmp_path)
    with client:
        started = client.post("/api/v1/experiment", headers=headers)
        assert started.status_code == 503, started.text
        detail = started.json()["detail"]
        assert detail["code"] == "experiment_start_failed"
        assert "Node exited during readiness: N10" in detail["message"] and "ready " in detail["message"]
        assert app.state.backend.cluster is None
        assert all(process.poll() is not None for process in owned["processes"].values())
        assert all(port_closed(port) for port in owned["ports"])
        assert client.get("/api/v1/experiment").json()["status"] == "failed"


@REAL
def test_real_tcp_limit_ends_start_with_clear_503_and_cleanup(tmp_path, monkeypatch):
    owned = {}

    async def n20_never_answers(topology, node_id, number):
        if not owned:
            cluster = app.state.backend.cluster
            owned.update(processes=dict(cluster.processes), ports=[n.port for n in cluster.topology.nodes])
        if node_id == "N20":
            await asyncio.sleep(0.05)
            raise TimeoutError()

    wrap_status(monkeypatch, n20_never_answers)
    client, headers, app = api_client(tmp_path)
    with client:
        started = time.monotonic()
        response = client.post("/api/v1/experiment", headers=headers)
        assert response.status_code == 503, response.text
        message = response.json()["detail"]["message"]
        assert message.startswith("ReadinessTimeout: 20-node link state did not converge within 15 s")
        assert "node: N20" in message and "ready 19/20" in message
        assert app.state.backend.cluster is None
        assert all(process.poll() is not None for process in owned["processes"].values())
        assert all(port_closed(port) for port in owned["ports"])
        assert time.monotonic() - started < 60
