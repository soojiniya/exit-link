"""10f LIVE API only: readiness check that survives one slow or refused status reply.

Why: the shared ``LocalCluster.wait_ready`` aborts on the first ``get_status`` error. In a
Windows LIVE start (2026-12-02) a single status reply took longer than its 1 s limit while
several node processes paused for 1-6 s right after the 20 sequential starts; the whole start
failed with HTTP 503 although 8 s of the 15 s readiness budget were left.

What changes, for the 10f LIVE API only (``ExperimentRuntime.new_cluster`` with profile 10f):
  * a status query that times out (``TimeoutError``) or cannot connect (``ConnectionFailed``)
    marks that node "not ready yet" and is asked again in a later pass;
  * everything else stays as in ``LocalCluster.wait_ready``: same 15 s total limit, same 1 s
    limit per status query (never longer than the time left), same convergence rule (every
    node reports all 20 advertisements with every link "up"), sequential polling, and an
    immediate failure when a node process has exited or a reply is malformed;
  * nodes are never restarted here; a node already reported converged is only asked again
    so that all nodes are confirmed in the same pass, exactly like the original rule;
  * on failure the error names the node, the phase, the last exception, elapsed/remaining
    time, attempts and how many nodes were ready, and ``readiness.json`` is written next to
    the node logs.

Not used by the 10f study runner (``experiments.ten_floor`` keeps ``TenFloorCluster``) or by
any 3f path (``LocalCluster``).
"""
import asyncio
import json
import time

from exit_link.communication.client import get_status
from exit_link.communication.protocol import ConnectionFailed
from exit_link.experiments.ten_floor import TenFloorCluster

STATUS_TIMEOUT = 1.0     # per status query, as in LocalCluster.wait_ready
READY_POLL = 0.04        # pause between passes when every reply arrived, as in LocalCluster.wait_ready
RETRY_INTERVAL = 0.2     # fixed pause before the next pass after a slow/refused reply
TRANSIENT = (TimeoutError, ConnectionFailed)


class ReadinessError(RuntimeError):
    """Readiness failed for a reason that a retry cannot fix (exited process, bad reply)."""

    def __init__(self, message, report):
        self.report = report
        super().__init__(message)


class ReadinessTimeout(ReadinessError, TimeoutError):
    """The 15 s readiness limit ran out before every node converged."""


def converged(status, count):
    return len(status.advertisements) == count and all(
        state == "up" for advertisement in status.advertisements for state in advertisement.links.values())


def describe_report(report):
    error = report["error_type"]
    if error:
        error += f": {report['error_message']}" if report["error_message"] else " (no message)"
        if report["error_node"] and report["error_node"] != report["node"]:
            error += f" at {report['error_node']}"
    node = report["node"]
    node_attempts = f" ({node}: {report['node_attempts']})" if node else ""
    return (f"phase: {report['phase']}; node: {node or '-'}; last error: {error or '-'}; "
            f"elapsed {report['elapsed_s']:.2f} s of {report['limit_s']:g} s (remaining {report['remaining_s']:.2f} s); "
            f"attempts {report['attempts_total']}{node_attempts}; ready {report['ready_nodes']}/{report['total_nodes']}")


class LiveTenFloorCluster(TenFloorCluster):
    """The 10f LIVE cluster: identical nodes and settings to ``TenFloorCluster``; only readiness differs."""

    readiness_report = None

    def _report(self, outcome, phase, started, deadline, timeout, attempts, transient, ready, passes,
                node=None, error=None, error_node=None):
        now = time.monotonic()
        nodes = [item.id for item in self.topology.nodes]
        report = {
            "outcome": outcome, "phase": phase, "node": node,
            "error_type": type(error).__name__ if error is not None else None,
            "error_message": str(error) if error is not None else None,
            "error_node": error_node if error is not None else None,
            "elapsed_s": round(now - started, 3), "limit_s": timeout, "remaining_s": round(max(0.0, deadline - now), 3),
            "attempts_total": sum(attempts.values()), "node_attempts": attempts.get(node) if node else None,
            "passes": passes, "transient_errors": sum(transient.values()),
            "transient_errors_by_node": {key: value for key, value in transient.items() if value},
            "ready_nodes": len(ready), "total_nodes": len(nodes),
            "not_ready": [item for item in nodes if item not in ready],
            "status_timeout_s": STATUS_TIMEOUT, "retry_interval_s": RETRY_INTERVAL,
        }
        self.readiness_report = report
        try:
            (self.directory / "readiness.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass  # the report is also carried by the exception and the API error text
        return report

    async def wait_ready(self, timeout=15):
        nodes = self.topology.nodes
        count = len(nodes)
        started = time.monotonic()
        deadline = started + timeout
        attempts = {node.id: 0 for node in nodes}
        transient = {node.id: 0 for node in nodes}
        ready, passes, last = set(), 0, None  # last = (node id, transient exception)

        def report(outcome, phase, node=None, error=None, error_node=None):
            return self._report(outcome, phase, started, deadline, timeout, attempts, transient, ready, passes,
                                node, error, error_node or node)

        while True:
            passes += 1
            complete, retried = True, False
            for node in nodes:
                process = self.processes[node.id]
                if process.poll() is not None:
                    exited = RuntimeError(f"process exit code {process.returncode}")
                    result = report("failed", "readiness: node process check", node.id, exited)
                    raise ReadinessError(f"Node exited during readiness: {node.id} ({describe_report(result)})", result)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    complete = False
                    break
                attempts[node.id] += 1
                try:
                    status = await get_status(self.topology, node.id, timeout=min(STATUS_TIMEOUT, remaining))
                except TRANSIENT as exc:
                    transient[node.id] += 1
                    last = (node.id, exc)
                    ready.discard(node.id)
                    complete, retried = False, True
                    continue
                except Exception as exc:  # malformed or unexpected reply: a retry would not fix it
                    result = report("failed", "readiness: status reply", node.id, exc)
                    raise ReadinessError(f"Unusable status reply during readiness: {node.id} ({describe_report(result)})",
                                         result) from exc
                if converged(status, count):
                    ready.add(node.id)
                else:
                    ready.discard(node.id)
                    complete = False
            if complete:
                report("ready", "readiness: complete")
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(RETRY_INTERVAL if retried else READY_POLL, remaining))

        if last is not None and last[0] not in ready:
            node, error, phase = last[0], last[1], "readiness: status query"
        else:
            pending = [node.id for node in nodes if node.id not in ready]
            node = pending[0] if pending else None
            error = last[1] if last is not None else None
            phase = "readiness: link-state convergence"
        result = report("failed", phase, node, error, last[0] if last is not None else None)
        raise ReadinessTimeout(f"{count}-node link state did not converge within {timeout:g} s ({describe_report(result)})", result)
