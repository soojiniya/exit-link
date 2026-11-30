"""Stage 3 of the 10-floor expansion: real-TCP stability checks on the 10f profile.

Starts 20 independent TCP node processes (28 links) through LocalCluster and records,
without changing any routing or retry behavior:

  A  normal operation for a fixed duration, once per state_ttl candidate
     (Heartbeat states, advertisement expiry, process exits, CPU/memory,
     Heartbeat RTT, advertisement age by hop distance, Heartbeat round period)
  B  N10 stop -> suspect/down at its neighbours -> propagation -> real N1->N20
     delivery -> N10 restart -> recovery, plus process/port cleanup evidence
  C  N10 stop followed immediately by a send (before Heartbeat confirms the
     failure): which routes the retries take and whether N10 is revisited
  D  N1->N20 delivery time with relay delay 0 / 0.2 / 0.35 and TTL 16 / 48

Every number in summary.json comes from a real process, socket or log line. A metric
that cannot be observed is written as null with a reason, never estimated.

    python scripts/stability_10f.py --out data/measured/stability-10f/<run-id>
"""
import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import networkx as nx

from exit_link.communication.client import get_status, send_reliably
from exit_link.communication.protocol import ReliableSend
from exit_link.simulation.diagnostics import port_evidence
from exit_link.simulation.processes import ClusterSettings, LocalCluster
from exit_link.topology.graphs import build_communication_graph

PROFILE = "10f"
SOURCE, DESTINATION, FAULT = "N1", "N20", "N10"
FAULT_NEIGHBOURS = ("N8", "N9", "N12")
# 3f values (LocalCluster defaults) with only state_ttl varied in phase A.
HEARTBEAT_PERSISTENT = False  # set from --heartbeat-mode
BASE = dict(timeout=1.5, heartbeat_interval=0.1, heartbeat_timeout=0.15, failure_threshold=2, recovery_threshold=2)


def now_wall():
    return datetime.now(timezone.utc)


def ms_since(start_ns):
    return (time.monotonic_ns() - start_ns) / 1e6


def summary(values, digits=2):
    values = sorted(v for v in values if v is not None)
    if not values:
        return {"n": 0}
    pick = lambda q: values[min(len(values) - 1, max(0, round(q * len(values) + 0.5) - 1))]  # nearest rank
    return {"n": len(values), "min": round(values[0], digits), "p50": round(pick(0.50), digits),
            "p95": round(pick(0.95), digits), "p99": round(pick(0.99), digits), "max": round(values[-1], digits),
            "mean": round(statistics.fmean(values), digits)}


# --- process CPU / memory (read-only OS counters) -------------------------------------------

class ProcessMeter:
    def __init__(self, pid):
        self.pid = pid
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            self.ctypes, self.wintypes = ctypes, wintypes
            self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel32.OpenProcess.restype = wintypes.HANDLE
            self.handle = self.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION

    def cpu_seconds(self):
        if os.name == "nt":
            ft = [self.wintypes.FILETIME() for _ in range(4)]
            if not self.kernel32.GetProcessTimes(self.handle, *[self.ctypes.byref(f) for f in ft]):
                return None
            value = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) / 1e7
            return value(ft[2]) + value(ft[3])
        try:
            fields = Path(f"/proc/{self.pid}/stat").read_text().rsplit(")", 1)[1].split()
            return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        except OSError:
            return None

    def memory_mb(self):
        """(current working set / RSS, peak working set / VmHWM) in MB."""
        if os.name == "nt":
            ctypes, wintypes = self.ctypes, self.wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            if not self.kernel32.K32GetProcessMemoryInfo(self.handle, ctypes.byref(counters), counters.cb):
                return None, None
            return counters.WorkingSetSize / 2**20, counters.PeakWorkingSetSize / 2**20
        try:
            text = Path(f"/proc/{self.pid}/status").read_text()
            field = lambda key: int(next(line.split()[1] for line in text.splitlines() if line.startswith(key))) / 1024
            return field("VmRSS:"), field("VmHWM:")
        except (OSError, StopIteration):
            return None, None

    def close(self):
        if os.name == "nt" and self.handle:
            self.kernel32.CloseHandle(self.handle)


def system_cpu_times():
    """(busy, total) seconds for the whole machine."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        value = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) / 1e7
        total = value(kernel) + value(user)  # kernel time includes idle time
        return total - value(idle), total
    fields = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    total = sum(fields) / os.sysconf("SC_CLK_TCK")
    idle = (fields[3] + fields[4]) / os.sysconf("SC_CLK_TCK")
    return total - idle, total


# --- loopback TCP state sampling (read-only) -----------------------------------------------------

def tcp_states():
    """Counts of TCP connection states on this machine (all ports)."""
    states = Counter()
    if os.name == "nt":
        import subprocess
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, timeout=20).stdout
        for line in out.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) == 5 and parts[0] == "TCP":
                states[parts[3]] += 1
        return dict(states)
    names = {"01": "ESTABLISHED", "06": "TIME_WAIT", "0A": "LISTENING", "08": "CLOSE_WAIT"}
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for line in Path(table).read_text().splitlines()[1:]:
                states[names.get(line.split()[3], line.split()[3])] += 1
        except OSError:
            pass
    return dict(states)


class TcpSampler:
    """Samples machine-wide TCP states every `interval` seconds in a worker thread."""
    def __init__(self, interval=5.0):
        self.interval, self.samples, self.task = interval, [], None

    async def run(self):
        started = time.monotonic()
        while True:
            try:
                states = await asyncio.to_thread(tcp_states)
            except Exception as exc:
                states = {"error": f"{type(exc).__name__}: {exc}"}
            self.samples.append({"t_s": round(time.monotonic() - started, 1), **states})
            await asyncio.sleep(self.interval)

    def __enter__(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
        return self

    def __exit__(self, *exc):
        self.task.cancel()

    def peak(self, state="TIME_WAIT"):
        values = [s.get(state, 0) for s in self.samples if "error" not in s]
        return max(values) if values else None


async def cooldown(limit, max_wait):
    """Wait (bounded) until machine-wide TIME_WAIT is at or below `limit`, so one phase's
    closed connections do not affect the next. Returns what was observed."""
    started, first = time.monotonic(), None
    while True:
        count = (await asyncio.to_thread(tcp_states)).get("TIME_WAIT", 0)
        first = count if first is None else first
        waited = time.monotonic() - started
        if count <= limit or waited >= max_wait:
            return {"time_wait_before": first, "time_wait_after": count, "waited_s": round(waited, 1),
                    "reached_limit": count <= limit}
        await asyncio.sleep(5)


# --- node log parsing (streaming; logs can be large) -------------------------------------------

def scan_logs(cluster, since_ns=None):
    """Counts and RTTs from every node log of this cluster."""
    transitions, rtt, rtt_by_link, probes, failed_probes, updates, lines, size = [], [], defaultdict(list), Counter(), Counter(), 0, 0, 0
    causes, failure_times, reconnects = Counter(), [], Counter()
    for entry in cluster.history:
        path = cluster.directory / entry["log"]
        size += path.stat().st_size
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                lines += 1
                if '"heartbeat_rtt"' in line:
                    record = json.loads(line)
                    if since_ns is not None and record["monotonic_ns"] < since_ns:
                        continue
                    link = (record["node"], record["peer"])
                    probes[link] += 1
                    if record["ok"]:
                        rtt.append(record["rtt_ms"])
                        rtt_by_link[frozenset(link)].append(record["rtt_ms"])
                    else:
                        failed_probes[link] += 1
                        f = record.get("failure") or {}
                        causes[f'{f.get("type")}:{f.get("reason")}:errno={f.get("errno")}:winerror={f.get("winerror")}'] += 1
                        failure_times.append(record["monotonic_ns"])
                elif '"state_updated"' in line:
                    updates += 1
                elif '"heartbeat_connection_opened"' in line:
                    record = json.loads(line)
                    if since_ns is None or record["monotonic_ns"] >= since_ns:
                        reconnects[record["node"]] += 1
                elif '"neighbor_' in line:
                    record = json.loads(line)
                    if since_ns is None or record["monotonic_ns"] >= since_ns:
                        transitions.append({key: record.get(key) for key in (
                            "node", "event", "neighbor", "previous", "status", "reason", "monotonic_ns",
                            "detection_since_first_failure_ms")})
    return {"transitions": transitions, "rtt": rtt, "rtt_by_link": rtt_by_link, "probes": probes,
            "failed_probes": failed_probes, "state_updated_lines": updates, "log_lines": lines, "log_bytes": size,
            "failure_causes": causes, "failure_times": failure_times, "heartbeat_connections_opened": reconnects}


def retry_log_counts(cluster):
    """Failed links the source excluded and duplicate deliveries, from the node logs."""
    failed_links, duplicates, timeouts_by_node, received = Counter(), Counter(), Counter(), set()
    for entry in cluster.history:
        with (cluster.directory / entry["log"]).open(encoding="utf-8") as handle:
            for line in handle:
                if '"retry_scheduled"' in line:
                    record = json.loads(line)
                    failed_links["-".join(record["failed_link"]) + ":" + record["previous_error"]] += 1
                elif '"duplicate_pending"' in line or '"event": "duplicate"' in line:
                    record = json.loads(line)
                    duplicates[f'{record["node"]}:{record["event"]}'] += 1
                elif '"event": "received"' in line:
                    received.add(json.loads(line)["message_id"])
                elif '"code": "timeout"' in line:
                    record = json.loads(line)
                    if record.get("code") == "timeout":
                        timeouts_by_node[record["node"]] += 1
    return {"retry_failed_links_cumulative": dict(failed_links), "duplicate_events_cumulative": dict(duplicates),
            "timeout_errors_by_node_cumulative": dict(timeouts_by_node),
            "distinct_messages_received_at_destination_cumulative": len(received)}


def make_cluster(directory, ttl, relay_delay=0.0):
    cluster = LocalCluster(directory, relay_delay=relay_delay, profile=PROFILE,
                           settings=ClusterSettings(**BASE, state_ttl=ttl, heartbeat_persistent=HEARTBEAT_PERSISTENT))
    cluster.node_module = "exit_link.simulation.stability_node"
    cluster.evidence_events = False  # 20 nodes x minutes of gossip: keep JSONL logs, not one huge JSON
    return cluster


async def start(cluster, ready_timeout=60):
    started = time.monotonic_ns()
    cluster.start_all()
    spawned_ms = ms_since(started)
    await cluster.wait_ready(timeout=ready_timeout)
    return {"spawn_all_ms": round(spawned_ms, 1), "ready_after_start_ms": round(ms_since(started), 1)}


async def close(cluster):
    ports = {node.id: node.port for node in cluster.topology.nodes}
    error = None
    try:
        await cluster.close()
    except Exception as exc:  # recorded, never hidden
        error = f"{type(exc).__name__}: {exc}"
    evidence = {node: port_evidence("127.0.0.1", port) for node, port in ports.items()}
    states = Counter(row["state"] for item in evidence.values() for row in item["connections"])
    listeners = sorted(node for node, item in evidence.items()
                       if any(row["state"] == "LISTENING" for row in item["connections"]))
    alive = cluster.alive_nodes()
    return {"cleanup_error": error, "alive_after_cleanup": alive,
            "owned_processes_spawned": len(cluster.history),
            "ports_bindable_now": sum(item["bind"]["available"] for item in evidence.values()),
            "ports_total": len(ports), "listening_after_cleanup": listeners,
            "connection_states_on_node_ports": dict(states),
            "netstat_visibility": "observed" if os.name == "nt" else "not_collected_on_this_os"}


def send_request(ttl, max_retries=3):
    return ReliableSend(source=SOURCE, destination=DESTINATION, payload="stability probe", ttl=ttl,
                        max_retries=max_retries)


async def deliver(cluster, ttl):
    request = send_request(ttl)
    started = time.monotonic_ns()
    try:
        result = await send_reliably(cluster.topology, request, timeout=40)
    except Exception as exc:
        return {"ttl": ttl, "success": False, "client_error": f"{type(exc).__name__}: {exc}",
                "client_elapsed_ms": round(ms_since(started), 2)}
    return {"ttl": ttl, "success": result.success, "client_elapsed_ms": round(ms_since(started), 2),
            "node_elapsed_ms": round(result.elapsed_ms, 2), "retries": result.retries,
            "ttl_remaining": result.ttl_remaining, "error": result.error.code if result.error else None,
            "attempts": [{"route": a.route, "outcome": a.outcome, "duration_ms": round(a.duration_ms, 2)}
                         for a in result.attempts],
            "ack_route": result.ack.route if result.ack else None,
            # True when the ACK came from a node that already held this message ID (cache or an
            # attempt still in flight), i.e. the success belongs to an earlier attempt.
            "ack_duplicate": result.ack.duplicate if result.ack else None,
            "error_node": result.error.node if result.error else None,
            "error_detail": result.error.detail[:300] if result.error else None}


# --- phase A ---------------------------------------------------------------------------------

async def phase_normal(root, ttl, duration, poll_interval):
    directory = root / f"A-normal-ttl{ttl:g}"
    cluster = make_cluster(directory, ttl)
    nodes = [node.id for node in cluster.topology.nodes]
    graph = build_communication_graph(cluster.topology)
    hops = dict(nx.all_pairs_shortest_path_length(graph))
    result = {"state_ttl": ttl, "settings": vars(cluster.settings) | {"relay_delay": 0.0}, "duration_s": duration,
              "status_poll_interval_s": poll_interval}
    try:
        result["startup"] = await start(cluster)
        meters = {node: ProcessMeter(cluster.processes[node].pid) for node in nodes}
        measure_from = time.monotonic_ns()
        cpu0 = {node: meter.cpu_seconds() for node, meter in meters.items()}
        sys0, wall0 = system_cpu_times(), time.monotonic()
        ages_by_hops, max_age_pair = defaultdict(list), {}
        status_rtt, status_errors, sweeps = [], Counter(), 0
        non_up, missing = Counter(), Counter()
        own_seq = {}  # node -> [(monotonic, sequence)] for the Heartbeat round period
        memory, exits = defaultdict(list), {}
        next_memory = 0.0
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            sweep_started = time.monotonic()
            sweeps += 1
            for node in nodes:
                process = cluster.processes[node]
                if process.poll() is not None and node not in exits:
                    exits[node] = {"returncode": process.returncode, "after_s": round(time.monotonic() - wall0, 2)}
                t = time.monotonic_ns()
                try:
                    status = await get_status(cluster.topology, node, timeout=1)
                except Exception as exc:
                    status_errors[f"{type(exc).__name__}:errno={getattr(exc, 'cause_errno', getattr(exc, 'errno', None))}"
                                  f":winerror={getattr(exc, 'cause_winerror', getattr(exc, 'winerror', None))}"] += 1
                    continue
                status_rtt.append(ms_since(t))
                wall = now_wall()
                for neighbour, state in status.neighbors.items():
                    if state.get("status") != "up":
                        non_up[f"{node}->{neighbour}:{state.get('status')}"] += 1
                origins = {ad.origin: ad for ad in status.advertisements}
                for origin in set(nodes) - set(origins):
                    missing[f"{node} lacks {origin}"] += 1
                for origin, ad in origins.items():
                    age = (wall - ad.generated_at).total_seconds() * 1000
                    ages_by_hops[hops[node][origin]].append(age)
                    key = f"{node}<-{origin}"
                    max_age_pair[key] = max(max_age_pair.get(key, 0), age)
                if node in origins:
                    own_seq.setdefault(node, []).append((time.monotonic(), origins[node].sequence))
            if time.monotonic() >= next_memory:
                for node, meter in meters.items():
                    memory[node].append(meter.memory_mb())
                next_memory = time.monotonic() + 5
            await asyncio.sleep(max(0.0, poll_interval - (time.monotonic() - sweep_started)))
        elapsed = time.monotonic() - wall0
        cpu1 = {node: meter.cpu_seconds() for node, meter in meters.items()}
        sys1 = system_cpu_times()
        for meter in meters.values():
            meter.close()
        per_node_cpu = {node: round((cpu1[node] - cpu0[node]) / elapsed * 100, 2)
                        for node in nodes if cpu0[node] is not None and cpu1[node] is not None}
        rounds = {}
        for node, points in own_seq.items():
            if len(points) > 1 and points[-1][1] > points[0][1]:
                rounds[node] = (points[-1][0] - points[0][0]) / (points[-1][1] - points[0][1]) * 1000
        logs = scan_logs(cluster, since_ns=measure_from)
        expected_links = {frozenset((e.source, e.target)) for e in cluster.topology.edges}
        result.update({
            "measured_s": round(elapsed, 1), "status_sweeps": sweeps,
            "process_exits": exits,
            "status_request_rtt_ms": summary(status_rtt), "status_errors": dict(status_errors),
            "neighbor_not_up_samples": dict(non_up), "neighbor_not_up_sample_total": sum(non_up.values()), "neighbor_transitions_in_logs_first_200": logs["transitions"][:200],
            "advertisement_missing_samples": dict(missing),
            "advertisement_age_ms_by_hops": {str(h): summary(v) for h, v in sorted(ages_by_hops.items())},
            "advertisement_max_age_ms": round(max(max_age_pair.values()), 1) if max_age_pair else None,
            "advertisement_max_age_pair": max(max_age_pair, key=max_age_pair.get) if max_age_pair else None,
            "heartbeat_round_period_ms": summary(rounds.values()),
            "heartbeat_rtt_ms": summary(logs["rtt"], 3),
            "heartbeat_rtt_ms_worst_link_p99": max(
                ((sorted(v)[min(len(v) - 1, round(0.99 * len(v)))], "-".join(sorted(k))) for k, v in logs["rtt_by_link"].items()),
                default=None),
            "heartbeat_links_probed": len({frozenset(k) for k in logs["probes"]}),
            "heartbeat_links_expected": len(expected_links),
            "heartbeat_probes": sum(logs["probes"].values()),
            "heartbeat_probe_failures": {f"{a}->{b}": n for (a, b), n in logs["failed_probes"].items()},
            "cpu_percent_of_one_core_per_node": summary(per_node_cpu.values()),
            "cpu_percent_of_one_core_all_nodes": round(sum(per_node_cpu.values()), 1),
            "machine_cpu_busy_percent": round((sys1[0] - sys0[0]) / (sys1[1] - sys0[1]) * 100, 1),
            "logical_cpus": os.cpu_count(),
            "working_set_mb_per_node_last": summary(m[-1][0] for m in memory.values() if m and m[-1][0]),
            "working_set_mb_per_node_peak": summary(m[-1][1] for m in memory.values() if m and m[-1][1]),
            "working_set_mb_all_nodes_last": round(sum(m[-1][0] for m in memory.values() if m and m[-1][0]), 1),
            "heartbeat_failure_causes": dict(logs["failure_causes"]),
            # Persistent mode only: streams opened during the measured window (0 = no reconnects).
            "heartbeat_connections_opened_in_window": sum(logs["heartbeat_connections_opened"].values()),
            "heartbeat_failures_per_10s": dict(sorted(Counter(
                int((t - measure_from) / 1e10) * 10 for t in logs["failure_times"]).items())),
            "neighbor_transition_counts": dict(Counter(t["event"] for t in logs["transitions"])),
            "log_lines": logs["log_lines"], "log_bytes": logs["log_bytes"],
            "state_updated_lines": logs["state_updated_lines"],
        })
    finally:
        result["cleanup"] = await close(cluster)
    return result


# --- phase B ---------------------------------------------------------------------------------

async def wait_until(predicate, reference_ns, timeout, interval=0.05):
    """ms from reference_ns until predicate() first holds (None on timeout)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if await predicate():
                return round(ms_since(reference_ns), 1)
        except Exception:
            pass
        await asyncio.sleep(interval)
    return None


async def phase_failure(root, ttl):
    directory = root / f"B-failure-recovery-ttl{ttl:g}"
    cluster = make_cluster(directory, ttl)
    topology = cluster.topology

    async def neighbour_is(node, wanted):
        status = await get_status(topology, node, timeout=1)
        return status.neighbors.get(FAULT, {}).get("status") == wanted

    async def sees_fault_link_down(observer):
        # An advertisement from any fault neighbour that reports its link to the fault as down.
        status = await get_status(topology, observer, timeout=1)
        return any(ad.origin in FAULT_NEIGHBOURS and ad.links.get(FAULT) == "down" for ad in status.advertisements)

    async def lacks_fault_advert(observer):
        status = await get_status(topology, observer, timeout=1)
        return all(ad.origin != FAULT for ad in status.advertisements)

    async def sees_fault_recovered(observer):
        status = await get_status(topology, observer, timeout=1)
        ad = next((a for a in status.advertisements if a.origin == FAULT), None)
        neighbours_up = all(any(a.origin == n and a.links.get(FAULT) == "up" for a in status.advertisements)
                            for n in FAULT_NEIGHBOURS)
        return ad is not None and all(v == "up" for v in ad.links.values()) and neighbours_up

    result = {"state_ttl": ttl, "fault": FAULT, "observers": [SOURCE, DESTINATION, "N2", "N19"]}
    try:
        result["startup"] = await start(cluster)
        result["alive_before"] = cluster.alive_nodes()
        result["ports_before"] = {FAULT: port_evidence("127.0.0.1", next(n.port for n in topology.nodes if n.id == FAULT))}
        result["before"] = await deliver(cluster, 48)
        kill = cluster.kill(FAULT)
        killed = kill["confirmed_monotonic_ns"]
        result["kill"] = kill
        result["fault_port_after_kill"] = port_evidence("127.0.0.1", next(n.port for n in topology.nodes if n.id == FAULT))
        polls = {}
        polls.update({f"{n}_suspect": wait_until(lambda n=n: neighbour_is(n, "suspect"), killed, 10, 0.05)
                      for n in FAULT_NEIGHBOURS})
        polls.update({f"{n}_down": wait_until(lambda n=n: neighbour_is(n, "down"), killed, 10, 0.05)
                      for n in FAULT_NEIGHBOURS})
        polls.update({f"{o}_sees_link_down": wait_until(lambda o=o: sees_fault_link_down(o), killed, 10)
                      for o in result["observers"]})
        polls.update({f"{o}_fault_advert_expired": wait_until(lambda o=o: lacks_fault_advert(o), killed, ttl + 5)
                      for o in (SOURCE, DESTINATION)})
        values = await asyncio.gather(*polls.values())
        result["status_poll_ms_since_kill"] = dict(zip(polls, values))
        result["after_failure"] = [await deliver(cluster, 48), await deliver(cluster, 16)]
        restart = time.monotonic_ns()
        try:
            cluster.start(FAULT)
            result["restart"] = {"started": True, "spawn_ms": round(ms_since(restart), 1)}
        except Exception as exc:
            result["restart"] = {"started": False, "error": f"{type(exc).__name__}: {exc}"[:800]}
        if result["restart"]["started"]:
            polls = {f"{n}_sees_up": wait_until(lambda n=n: neighbour_is(n, "up"), restart, 15) for n in FAULT_NEIGHBOURS}
            polls.update({f"{o}_sees_recovered": wait_until(lambda o=o: sees_fault_recovered(o), restart, 15)
                          for o in result["observers"]})
            values = await asyncio.gather(*polls.values())
            result["restart"]["status_poll_ms_since_restart"] = dict(zip(polls, values))
            result["after_recovery"] = await deliver(cluster, 48)
            result["after_recovery_route_uses_fault"] = FAULT in (result["after_recovery"].get("ack_route") or [])
        logs = scan_logs(cluster, since_ns=killed)
        result["log_transitions_after_kill"] = [
            {**t, "ms_since_kill": round((t["monotonic_ns"] - killed) / 1e6, 1)} for t in logs["transitions"]
            if t["neighbor"] == FAULT or t["node"] == FAULT]
        result["log_transitions_other_links"] = [
            {**t, "ms_since_kill": round((t["monotonic_ns"] - killed) / 1e6, 1)} for t in logs["transitions"]
            if t["neighbor"] != FAULT and t["node"] != FAULT]
    finally:
        result["cleanup"] = await close(cluster)
    return result


# --- phase C ---------------------------------------------------------------------------------

async def phase_retransmit(root, ttl, trials):
    directory = root / f"C-retransmit-before-detection-ttl{ttl:g}"
    cluster = make_cluster(directory, ttl)
    result = {"state_ttl": ttl, "trials": []}
    try:
        result["startup"] = await start(cluster)
        for trial in range(trials):
            for message_ttl in (48, 16):
                await cluster.wait_ready(timeout=30)
                kill = cluster.kill(FAULT)
                sent_ns = time.monotonic_ns()
                outcome = await deliver(cluster, message_ttl)
                outcome["send_started_ms_after_kill"] = round((sent_ns - kill["confirmed_monotonic_ns"]) / 1e6, 2)

                async def all_neighbours_down():
                    for n in FAULT_NEIGHBOURS:
                        status = await get_status(cluster.topology, n, timeout=1)
                        if status.neighbors.get(FAULT, {}).get("status") != "down":
                            return False
                    return True
                outcome["all_neighbours_down_ms_after_kill"] = await wait_until(
                    all_neighbours_down, kill["confirmed_monotonic_ns"], 10)
                logs = scan_logs(cluster, since_ns=kill["confirmed_monotonic_ns"])
                downs = [t["monotonic_ns"] for t in logs["transitions"] if t["neighbor"] == FAULT and t["status"] == "down"]
                outcome["first_neighbor_down_ms_after_kill"] = (
                    round((min(downs) - kill["confirmed_monotonic_ns"]) / 1e6, 1) if downs else None)
                outcome["sent_before_any_down"] = bool(not downs or sent_ns < min(downs))
                routes = [a["route"] for a in outcome.get("attempts", [])]
                outcome["attempts_through_fault"] = sum(FAULT in r for r in routes)
                outcome["revisited_fault_after_first_attempt"] = any(FAULT in r for r in routes[1:])
                result["trials"].append({"trial": trial + 1, **outcome})
                cluster.start(FAULT)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:800]
    finally:
        result["cleanup"] = await close(cluster)
    return result


# --- phase D ---------------------------------------------------------------------------------

async def phase_timing(root, ttl, relay_delay, sends):
    directory = root / f"D-timing-relay{relay_delay:g}-ttl{ttl:g}"
    cluster = make_cluster(directory, ttl, relay_delay=relay_delay)
    result = {"state_ttl": ttl, "relay_delay_s": relay_delay, "node_timeout_s": cluster.settings.timeout}
    try:
        result["startup"] = await start(cluster)
        for message_ttl in (16, 48):
            outcomes = [await deliver(cluster, message_ttl) for _ in range(sends)]
            result[f"ttl{message_ttl}"] = {
                "sends": len(outcomes), "success": sum(o["success"] for o in outcomes),
                "errors": dict(Counter(o.get("error") or o.get("client_error") for o in outcomes if not o["success"])),
                "attempts": dict(Counter(len(o.get("attempts", [])) for o in outcomes)),
                "client_elapsed_ms": summary(o["client_elapsed_ms"] for o in outcomes),
                "success_elapsed_ms": summary(o["client_elapsed_ms"] for o in outcomes if o["success"]),
                "first_attempt_outcomes": dict(Counter(o["attempts"][0]["outcome"] for o in outcomes if o.get("attempts"))),
                "success_via_duplicate_ack": sum(bool(o.get("ack_duplicate")) for o in outcomes),
                **retry_log_counts(cluster),
                "examples": outcomes[:2]}
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:800]
    finally:
        result["cleanup"] = await close(cluster)
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=300)
    parser.add_argument("--ttls", default="3,6")
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--sends", type=int, default=20)
    parser.add_argument("--phases", default="ABCD")
    parser.add_argument("--poll-interval", type=float, default=1.0,
                        help="seconds between status sweeps of all 20 nodes in phase A")
    parser.add_argument("--cooldown-time-wait", type=int, default=2000)
    parser.add_argument("--heartbeat-mode", choices=("oneshot", "persistent"), default="oneshot")
    parser.add_argument("--cooldown-max", type=float, default=240)
    args = parser.parse_args()
    global HEARTBEAT_PERSISTENT
    HEARTBEAT_PERSISTENT = args.heartbeat_mode == "persistent"
    if args.out.exists():
        raise SystemExit(f"STOP: {args.out} already exists")
    args.out.mkdir(parents=True)
    ttls = [float(v) for v in args.ttls.split(",")]
    report = {"profile": PROFILE, "started_at": now_wall().isoformat(), "python": sys.version,
              "platform": platform.platform(), "logical_cpus": os.cpu_count(),
              "base_settings": BASE | {"heartbeat_persistent": HEARTBEAT_PERSISTENT}, "phases": {}}
    path = args.out / "summary.json"
    save = lambda: path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    report["options"] = {k: str(v) for k, v in vars(args).items()}
    report["cooldowns"] = {}

    async def run(name, coroutine_factory):
        report["cooldowns"][name] = await cooldown(args.cooldown_time_wait, args.cooldown_max)
        save()
        with TcpSampler() as sampler:
            report["phases"][name] = await coroutine_factory()
        report["phases"][name]["tcp_time_wait_peak_during_phase"] = sampler.peak()
        report["phases"][name]["tcp_states_samples_during_phase"] = sampler.samples
        save()
    if "A" in args.phases:
        for ttl in ttls:
            await run(f"A_normal_ttl{ttl:g}", lambda ttl=ttl: phase_normal(args.out, ttl, args.duration, args.poll_interval))
    if "B" in args.phases:
        for ttl in ttls:
            await run(f"B_failure_recovery_ttl{ttl:g}", lambda ttl=ttl: phase_failure(args.out, ttl))
    if "C" in args.phases:
        await run("C_retransmit_before_detection", lambda: phase_retransmit(args.out, ttls[0], args.trials))
    if "D" in args.phases:
        for relay in (0.0, 0.2, 0.35):
            await run(f"D_timing_relay{relay:g}", lambda relay=relay: phase_timing(
                args.out, ttls[0], relay, args.sends if relay == 0 else max(3, args.sends // 4)))
    report["finished_at"] = now_wall().isoformat()
    save()
    print(path)


if __name__ == "__main__":
    asyncio.run(main())
