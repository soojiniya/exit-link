"""Owned localhost subprocesses for real fault experiments (not graph simulation)."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from exit_link.communication.client import get_status, stop_node
from exit_link.communication.protocol import utc_now
from exit_link.fault_detection.state import HeartbeatConfig
from exit_link.topology.loader import load_communication
from exit_link.topology.models import CommunicationTopology
from exit_link.simulation.diagnostics import port_evidence


class ClusterCleanupError(RuntimeError):
    """Cleanup reported failures. `alive` lists nodes whose exit is still unconfirmed.

    Each failure has a `kind`: "unexpected_exit" (already exited without an injected
    fault or a confirmed normal stop), "shutdown_unconfirmed" (normal stop was not
    confirmed; a forced kill was attempted) or "kill_unconfirmed" (the process may still
    be running). Only the last kind leaves a process that the owner must keep tracking.
    """
    def __init__(self, failures, alive):
        self.failures, self.alive = failures, alive
        super().__init__(f"Cluster cleanup failed: {failures}")


class NodeStartError(RuntimeError):
    def __init__(self, node_id, record):
        self.record = record
        super().__init__(f"Node {node_id} startup failed: " + json.dumps(record["failure"], ensure_ascii=False))


def read_events(path):
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return records


@dataclass(frozen=True)
class ClusterSettings:
    """Per-node timing passed to every owned process. The defaults are the verified
    3-floor values; other profiles pass their own settings explicitly."""
    timeout: float = 1.5
    heartbeat_interval: float = 0.1
    heartbeat_timeout: float = 0.15
    failure_threshold: int = 2
    recovery_threshold: int = 2
    state_ttl: float = 3.0
    # Opt-in persistent Heartbeat streams; False keeps the verified 3f command unchanged.
    heartbeat_persistent: bool = False
    # Opt-in forwarding connect limit (10f evaluation only); None adds no argument.
    connect_timeout: float | None = None

    def __post_init__(self):
        HeartbeatConfig(self.heartbeat_interval, self.heartbeat_timeout, self.failure_threshold,
                        self.recovery_threshold, self.state_ttl)
        if not self.timeout > 0:
            raise ValueError("Node timeout must be positive")
        if self.connect_timeout is not None and not 0 < self.connect_timeout <= self.timeout:
            raise ValueError("connect_timeout must be positive and not exceed the node timeout")

    def arguments(self):
        number = lambda value: format(value, "g")
        return ["--timeout", number(self.timeout), "--resilient",
                "--heartbeat-interval", number(self.heartbeat_interval),
                "--heartbeat-timeout", number(self.heartbeat_timeout),
                "--failure-threshold", str(self.failure_threshold),
                "--recovery-threshold", str(self.recovery_threshold), "--state-ttl", number(self.state_ttl),
                *(["--heartbeat-persistent"] if self.heartbeat_persistent else []),
                *(["--connect-timeout", number(self.connect_timeout)] if self.connect_timeout is not None else [])]


class LocalCluster:
    node_module = "exit_link.communication"
    # Store every node event in evidence.json on close. Long many-node runs can turn
    # this off and keep the per-node JSONL logs on disk instead.
    evidence_events = True
    # Verified 3f node timing; also covers instances built without __init__ (immutable, safe to share).
    settings = ClusterSettings()

    def __init__(self, directory, relay_delay=0.35, profile=None, settings=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.processes, self.logs, self.handles, self.history, self.faults = {}, {}, [], [], []
        # A spawned child is owned even before it reports node_started.
        self.starting = {}
        self.relay_delay = relay_delay
        self.settings = settings if settings is not None else ClusterSettings()
        data = load_communication(profile=profile).model_dump()
        reservations = []
        try:
            for node in data["nodes"]:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", 0))
                reservations.append(sock)
                node["port"] = sock.getsockname()[1]
            self.topology = CommunicationTopology.model_validate(data)
        finally:
            for sock in reservations:
                sock.close()
        self.path = self.directory / "communication.json"
        self.path.write_text(self.topology.model_dump_json(indent=2), encoding="utf-8")

    def start(self, node_id):
        config = next((node for node in self.topology.nodes if node.id == node_id), None)
        if config is None:
            raise ValueError(f"Unknown node: {node_id}")
        if node_id in self.processes and self.processes[node_id].poll() is None:
            raise RuntimeError(f"Node already running: {node_id}")
        if any(owned_node == node_id and child.poll() is None
               for owned_node, child in self.starting.values()):
            raise RuntimeError(f"Node startup still owns a process: {node_id}")
        log = self.directory / f"{node_id}-{len(self.history)}.jsonl"
        handle = log.open("w", encoding="utf-8")
        self.handles.append(handle)
        env = dict(os.environ, PYTHONUTF8="1")
        executable = sys.executable
        if sys.platform == "win32" and sys.prefix != sys.base_prefix:
            executable = sys._base_executable
            env["__PYVENV_LAUNCHER__"] = sys.executable
        command = [executable, "-m", self.node_module, "node", "--id", node_id,
                   "--topology", str(self.path), *self.settings.arguments(),
                   "--relay-delay", str(self.relay_delay),
                   "--guidance-state", str(self.directory / f"guidance-{node_id}.json")]
        process = subprocess.Popen(command, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.starting[process.pid] = (node_id, process)
        record = {"node": node_id, "pid": process.pid, "log": log.name, "command": command}
        self.history.append(record)
        deadline = time.monotonic() + 15
        try:
            while time.monotonic() < deadline:
                start = next((item for item in read_events(log) if item.get("event") == "node_started"), None)
                if start is not None:
                    record.update(runtime_pid=start["pid"], parent_pid=start["parent_pid"])
                    if start["pid"] != process.pid or process.poll() is not None:
                        raise RuntimeError("Owned runtime PID or process readiness check failed")
                    # Move a confirmed start from provisional to the active node slot.
                    # A failed child must not replace the last owned process/log.
                    self.processes[node_id], self.logs[node_id] = process, log
                    self.starting.pop(process.pid, None)
                    record["startup_status"] = "started"
                    return
                if process.poll() is not None:
                    raise RuntimeError(log.read_text(encoding="utf-8"))
                time.sleep(0.02)
            raise TimeoutError(f"Startup timeout: {node_id}")
        except Exception as exc:
            cleanup_error = None
            if process.poll() is None:
                try:
                    process.kill()
                    process.wait(timeout=5)
                except Exception as stop_error:
                    cleanup_error = str(stop_error) or type(stop_error).__name__
            if process.poll() is not None:
                self.starting.pop(process.pid, None)
            failed = next((item for item in reversed(read_events(log)) if item.get("event") == "command_failed"), {})
            record["startup_status"] = "failed"
            record["failure"] = {"node": node_id, "host": config.host, "port": config.port,
                "pid": process.pid, "exit_code": process.returncode, "reason": failed.get("reason", type(exc).__name__),
                "errno": failed.get("errno"), "winerror": failed.get("winerror"),
                "detail": failed.get("detail", str(exc)), "port_evidence": port_evidence(config.host, config.port),
                "cleanup_error": cleanup_error, "owned_alive": process.poll() is None}
            (self.directory / f"startup-failure-{process.pid}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            raise NodeStartError(node_id, record) from exc

    def start_all(self):
        for node in self.topology.nodes:
            self.start(node.id)

    def kill(self, node_id):
        process = self.processes[node_id]
        if process.poll() is not None:
            raise RuntimeError(f"Node is already stopped: {node_id}")
        record = {"node": node_id, "pid": process.pid, "fault": "owned_process_kill",
                  "issued_at": utc_now().isoformat(), "issued_monotonic_ns": time.monotonic_ns()}
        process.kill()
        process.wait(timeout=5)
        record["confirmed_monotonic_ns"] = time.monotonic_ns()
        self.faults.append(record)
        return record

    def records(self, node_id, event=None, message_id=None):
        return [item for item in read_events(self.logs[node_id])
                if (event is None or item.get("event") == event)
                and (message_id is None or item.get("message_id") == str(message_id))]

    async def wait_status(self, node_id, neighbor, state, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = await get_status(self.topology, node_id, timeout=1)
            if status.neighbors.get(neighbor, {}).get("status") == state:
                return {"observed_monotonic_ns": time.monotonic_ns(), "status": status.model_dump(mode="json")}
            await asyncio.sleep(0.02)
        raise TimeoutError(f"{node_id} did not observe {neighbor}={state}")

    async def wait_ready(self, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            complete = True
            for node in self.topology.nodes:
                if self.processes[node.id].poll() is not None:
                    raise RuntimeError(f"Node exited during readiness: {node.id}")
                status = await get_status(self.topology, node.id, timeout=1)
                if len(status.advertisements) != len(self.topology.nodes) or any(
                    state != "up" for advertisement in status.advertisements for state in advertisement.links.values()
                ):
                    complete = False
            if complete:
                return
            await asyncio.sleep(0.04)
        count = len(self.topology.nodes)
        raise TimeoutError("Six-node link state did not converge" if count == 6 else f"{count}-node link state did not converge")

    async def wait_event(self, node_id, event, message_id, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            records = self.records(node_id, event, message_id)
            if records:
                return records[-1]
            await asyncio.sleep(0.01)
        raise TimeoutError(f"Missing real event: {node_id} {event} {message_id}")

    def alive_nodes(self):
        alive = {node_id for node_id, process in self.processes.items() if process.poll() is None}
        alive.update(node_id for node_id, process in getattr(self, "starting", {}).values()
                     if process.poll() is None)
        return sorted(alive)

    async def close(self):
        # Processes (by PID) whose exit was already confirmed, with any failure already
        # reported, by an earlier close() call are skipped: a retry only handles the rest.
        released = getattr(self, "released", None)
        if released is None:
            released = self.released = set()
        attempt = getattr(self, "cleanup_attempts", 0)
        self.cleanup_attempts = attempt + 1
        failures = []
        try:
            for pid, (node_id, process) in list(getattr(self, "starting", {}).items()):
                if process.poll() is None:
                    try:
                        process.kill()
                        process.wait(timeout=5)
                    except Exception as exc:
                        failures.append({"node": node_id, "pid": pid, "kind": "kill_unconfirmed",
                                         "error": str(exc) or type(exc).__name__})
                if process.poll() is not None:
                    self.starting.pop(pid, None)
            for node_id, process in self.processes.items():
                if process.pid in released and process.poll() is not None:
                    continue
                if process.poll() is not None:
                    injected = any(fault["pid"] == process.pid for fault in self.faults)
                    normal = process.returncode == 0 and bool(self.records(node_id, "node_stopped"))
                    if not injected and not normal:
                        failures.append({"node": node_id, "kind": "unexpected_exit",
                                         "error": "Unexpected process exit without injected fault or normal shutdown"})
                    released.add(process.pid)
                    continue
                try:
                    await stop_node(self.topology, node_id, timeout=3)
                    process.wait(timeout=5)
                    if process.returncode != 0 or not self.records(node_id, "node_stopped"):
                        raise RuntimeError("Normal node shutdown was not confirmed")
                except Exception as exc:
                    failures.append({"node": node_id, "kind": "shutdown_unconfirmed", "error": str(exc) or type(exc).__name__})
                    if process.poll() is None:
                        # A forced kill that cannot be confirmed must not stop cleanup of
                        # the remaining nodes; the node stays owned for a later retry.
                        try:
                            process.kill()
                            process.wait(timeout=5)
                        except Exception as kill_error:
                            failures.append({"node": node_id, "kind": "kill_unconfirmed", "error": "Forced kill not confirmed: "
                                             + (str(kill_error) or type(kill_error).__name__)})
                if process.poll() is not None:
                    released.add(process.pid)
        finally:
            for handle in self.handles:
                handle.close()
            evidence = {"transport": "real_tcp_loopback", "topology_origin": "simulation",
                        "observation_origin": "real_process", "processes": self.history, "faults": self.faults,
                        "cleanup_failures": failures, "cleanup_attempt": attempt + 1,
                        "alive_after_cleanup": self.alive_nodes(),
                        "events": {entry["log"]: read_events(self.directory / entry["log"]) for entry in self.history}
                        if self.evidence_events else None}
            if not self.evidence_events:
                evidence["event_logs"] = [entry["log"] for entry in self.history]
            # Keep the first evidence file unchanged; retries get their own file.
            name = "evidence.json" if attempt == 0 else f"evidence-retry-{attempt}.json"
            (self.directory / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        if failures:
            raise ClusterCleanupError(failures, self.alive_nodes())
