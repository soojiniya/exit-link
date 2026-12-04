"""Runner of the robust/fairness supplementary study (protocol ``ten_floor_robust_v1``).

One cell = 20 fresh node processes, one method, one condition, three messages, an 11 s
observation window measured from t0 (window start, after a 0.6 s warm-up). Every fault of a
fixed ("absolute") schedule is injected at t0 + offset by the runner, whatever the method and
whatever has happened to the messages. The only event-triggered fault is the in-flight first
fault (C3): message 1 is held 0.3 s at N8 on its first relay and N10 is killed when that
``relay_wait`` appears; up to that event every method sends the same message on P.

Stored apart from the 400-cell study: results under ``data/measured/ten-floor-robust/``
only, its own protocol id, seeds, schedule hash and source hash (this package plus the exact
``exit_link`` files it depends on). The existing runners and data are never modified.
"""
import asyncio
import hashlib
import json
import os
import platform
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from exit_link.communication import protocol
from exit_link.communication.client import get_status
from exit_link.experiments.aligned_v3 import validate_response
from exit_link.experiments.comparison import check_ports, now
from exit_link.experiments.safety import atomic_json
from exit_link.experiments.ten_floor import (at, compress_logs, file_sha256, owned_orphans, percentile, tcp_states,
                                             terminate)
from exit_link.simulation.processes import ClusterSettings, LocalCluster, read_events
from exit_link.topology.loader import load_communication
from exit_link_robust.policy import METHODS, RobustPolicy

PROTOCOL = "ten_floor_robust_v1"
PROFILE = "10f"
SOURCE, DESTINATION = "N1", "N20"
PRIMARY = ["N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20"]
BACKUP = ["N1", "N3", "N5", "N7", "N9", "N11", "N13", "N15", "N17", "N19", "N20"]
STAGES = ("pilot", "main")
RESULTS_ROOT_NAME = "ten-floor-robust"
PREREGISTRATION = Path(__file__).resolve().parents[2] / "docs" / "ten-floor-robust-study-design.md"
FROZEN_MARK = "STATUS: FROZEN"

SETTINGS = dict(
    profile=PROFILE, source=SOURCE, destination=DESTINATION, primary_route=PRIMARY, backup_route=BACKUP,
    ttl=48, max_retries=3, payload_bytes=256, client_timeout_seconds=7.5, observation_window_seconds=11.0,
    warmup_seconds=0.6, scheduling_tolerance_ms=100,
    send_offsets_seconds=dict(standard=[0.05, 2.5, 4.0], inflight=[0.0, 2.5, 4.0], info_lead=[1.0, 2.5, 4.0]),
    node_hop_timeout_seconds=1.5, connect_timeout_seconds=0.3, relay_delay_seconds=0.0,
    hold_seconds=0.3,
    heartbeat=dict(interval_seconds=0.1, timeout_seconds=0.15, failure_threshold=2, recovery_threshold=2,
                   state_ttl_seconds=6.0, enabled_for=["exit_link"], persistent=True),
    retry=dict(deadline_seconds=6.0, attempt_reserve_seconds=1.5, pause_seconds=0.5, memory_ttl_seconds=6.0,
               wait="equal_pause for every method"),
)

# kind -> what the runner does. Offsets are seconds after t0. "second_at" is absolute.
MAIN_CONDITIONS = {
    "C0-normal": dict(kind="normal"),
    **{f"C1-single-{n}": dict(kind="single", node=n) for n in ("N3", "N4", "N9", "N10", "N15", "N16")},
    "C2-info-lead-N10": dict(kind="info_lead", node="N10"),
    "C3-inflight-N10": dict(kind="inflight", node="N10", hold_node="N8"),
    "C4-second-N12": dict(kind="second", node="N10", hold_node="N11", second="N12", second_at=1.0),
    "C4-second-N13": dict(kind="second", node="N10", hold_node="N11", second="N13", second_at=1.0),
    **{f"C5-restart-D{d}": dict(kind="restart", node="N10", restart_at=d) for d in (0.5, 1.0, 2.0)},
    "C6-no-route": dict(kind="cut", nodes=["N10", "N9"]),
    "C7-double-N10-N13": dict(kind="double", nodes=["N10", "N13"]),
}
MAIN_BLOCKS = {name: (8 if name.startswith(("C2", "C4", "C5")) else 4) for name in MAIN_CONDITIONS}
# Pilot: same mechanisms, fault locations NOT used in the main study.
PILOT_CONDITIONS = {
    "P0-normal": dict(kind="normal"),
    "P1-single-N6": dict(kind="single", node="N6"),
    "P1-single-N7": dict(kind="single", node="N7"),
    "P2-info-lead-N6": dict(kind="info_lead", node="N6"),
    "P3-inflight-N6": dict(kind="inflight", node="N6", hold_node="N4"),
    "P4-second-N6": dict(kind="second", node="N2", hold_node="N5", second="N6", second_at=1.0),
    "P4-second-N7": dict(kind="second", node="N2", hold_node="N5", second="N7", second_at=1.0),
    # added after pilot 1: first fault NOT adjacent to the source (N2 is detected by N1 itself at once)
    "P4b-second-N7": dict(kind="second", node="N14", hold_node="N5", second="N7", second_at=1.0),
    "P5-restart-N6-D1.0": dict(kind="restart", node="N6", restart_at=1.0),
    "P6-no-route": dict(kind="cut", nodes=["N6", "N5"]),
    "P7-double-N6-N17": dict(kind="double", nodes=["N6", "N17"]),
}
PILOT_BLOCKS = {name: 1 for name in PILOT_CONDITIONS}
# 4x4 Williams square over (F, B, R, E): each method once per position, first-order carry-over balanced.
WILLIAMS = [["fixed_retry", "backup_route", "exit_link", "reactive_reroute"],
            ["backup_route", "reactive_reroute", "fixed_retry", "exit_link"],
            ["reactive_reroute", "exit_link", "backup_route", "fixed_retry"],
            ["exit_link", "fixed_retry", "reactive_reroute", "backup_route"]]
SEEDS = dict(pilot=20261205, main=20261210)
DEPENDENCIES = [  # exit_link files the robust code imports or runs (hashed into every plan)
    "communication/__init__.py", "communication/__main__.py", "communication/client.py", "communication/node.py",
    "communication/protocol.py", "communication/reliable.py", "routing/communication.py", "topology/graphs.py",
    "topology/loader.py", "topology/models.py", "simulation/processes.py", "fault_detection/heartbeat.py",
    "fault_detection/models.py", "fault_detection/state.py", "experiments/node.py", "experiments/ten_floor.py",
    "experiments/comparison.py", "experiments/safety.py", "experiments/aligned_v3.py", "experiments/retry_10f.py",
    "data/simulation/communication_10f.json", "data/simulation/building_10f.json"]


def conditions_for(stage):
    return (PILOT_CONDITIONS, PILOT_BLOCKS) if stage == "pilot" else (MAIN_CONDITIONS, MAIN_BLOCKS)


# ---------------------------------------------------------------- provenance
REPO = Path(__file__).resolve().parents[2]
STUDY_PATHS = ["src/exit_link_robust", "scripts/run_ten_floor_robust.py", "docs/ten-floor-robust-study-design.md",
               *[f"src/exit_link/{name}" for name in DEPENDENCIES]]
MANIFEST_KEYS = ("FROZEN_SOURCE_SHA256", "FROZEN_SETTINGS_SHA256", "FROZEN_CONDITIONS_SHA256", "FROZEN_SCHEDULE_SHA256")
NONCOMPARABLE_STOP = dict(min_completed=20, max_rate=0.10)


def lf_sha256(path):
    """SHA-256 of the file with CRLF normalised to LF: the same value on a CRLF or LF checkout."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def source_hashes():
    """This package (*.py), the exit_link files it depends on and the CLI script, LF-normalised.
    The pre-registration document is deliberately NOT included (no circular reference)."""
    package = Path(__file__).resolve().parent
    exit_link = package.parent / "exit_link"
    hashes = {f"exit_link_robust/{p.relative_to(package).as_posix()}": lf_sha256(p)
              for p in sorted(package.rglob("*.py"))}
    hashes.update({f"exit_link/{name}": lf_sha256(exit_link / name) for name in DEPENDENCIES})
    hashes["scripts/run_ten_floor_robust.py"] = lf_sha256(REPO / "scripts" / "run_ten_floor_robust.py")
    return hashes


def environment():
    import networkx
    import pydantic
    return dict(python=sys.version, executable=sys.executable, platform=platform.platform(),
                networkx=networkx.__version__, pydantic=pydantic.__version__, cpu_count=os.cpu_count())


def preregistration():
    """(sha256 of LF-normalised bytes, frozen?) or (None, False) if the document is missing."""
    if not PREREGISTRATION.is_file():
        return None, False
    data = PREREGISTRATION.read_bytes().replace(b"\r\n", b"\n")
    # frozen only by an exact status line; the phrase inside prose or code never counts
    status = [line.strip() for line in data.decode("utf-8").split("\n") if line.strip().startswith("STATUS:")]
    return hashlib.sha256(data).hexdigest(), status[:1] == [FROZEN_MARK]


def canonical_sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def frozen_values():
    """What the frozen manifest of the pre-registration must contain for the current code."""
    return dict(FROZEN_SOURCE_SHA256=canonical_sha256(source_hashes()),
                FROZEN_SETTINGS_SHA256=canonical_sha256(SETTINGS),
                FROZEN_CONDITIONS_SHA256=canonical_sha256(dict(conditions=MAIN_CONDITIONS, blocks=MAIN_BLOCKS)),
                FROZEN_SCHEDULE_SHA256=canonical_sha256(build_schedule("main")))


def document_manifest():
    if not PREREGISTRATION.is_file():
        return {}
    found = {}
    for line in PREREGISTRATION.read_text(encoding="utf-8").splitlines():
        key, _, value = line.strip().strip("`").partition(":")
        if key in MANIFEST_KEYS:
            found[key] = value.strip().strip("`")
    return found


def git_state():
    import subprocess
    def git(*args):
        out = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=60,
                             env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
        return out.returncode, out.stdout.decode("utf-8", "replace").strip()
    code, head = git("rev-parse", "HEAD")
    _, dirty = git("status", "--porcelain", "--untracked-files=all", "--", *STUDY_PATHS)
    dirty = [line for line in dirty.splitlines() if line.strip() and "__pycache__" not in line]
    return dict(commit=head if code == 0 else None, dirty_study_files=dirty)


def check_main_ready():
    """Every condition for preparing the main plan; nothing is written."""
    document, frozen = preregistration()
    manifest, expected, git = document_manifest(), frozen_values(), git_state()
    checks = dict(document_present=document is not None, status_frozen=frozen,
                  manifest_complete=set(manifest) == set(MANIFEST_KEYS),
                  manifest_matches_code={k: manifest.get(k) == v for k, v in expected.items()},
                  git_commit=git["commit"], study_files_committed_and_clean=not git["dirty_study_files"])
    ready = bool(checks["document_present"] and frozen and checks["manifest_complete"]
                 and all(checks["manifest_matches_code"].values()) and git["commit"]
                 and checks["study_files_committed_and_clean"])
    return dict(ready=ready, checks=checks, expected=expected, document_manifest=manifest,
                preregistration_sha256=document, dirty_study_files=git["dirty_study_files"])


# ---------------------------------------------------------------- schedule
def build_schedule(stage, seed=None):
    """Blocks of four cells (one per method, Williams order). Each condition walks the Williams
    rows from a seeded start; all blocks are then shuffled together with the same seed."""
    conditions, blocks = conditions_for(stage)
    rng = random.Random(SEEDS[stage] if seed is None else seed)
    all_blocks = []
    for name in conditions:
        start = rng.randrange(4)
        for block in range(blocks[name]):
            all_blocks.append((name, block, WILLIAMS[(start + block) % 4]))
    rng.shuffle(all_blocks)
    schedule = []
    for block_index, (name, block, order) in enumerate(all_blocks):
        for position, method in enumerate(order):
            schedule.append(dict(condition=name, block=block, block_index=block_index, position_in_block=position,
                                 method=method))
    return schedule


def order_balance(schedule):
    """(condition, method, position) counts: equal for every pair when blocks are a multiple of 4."""
    counts = {}
    for cell in schedule:
        key = (cell["condition"], cell["method"], cell["position_in_block"])
        counts[key] = counts.get(key, 0) + 1
    return counts


# ---------------------------------------------------------------- output safety
def check_output(directory):
    directory = Path(directory).resolve()
    if directory.exists():
        raise FileExistsError(f"{directory} already exists; results are never overwritten")
    parts = [p.name for p in [directory, *directory.parents]]
    if RESULTS_ROOT_NAME not in parts:
        raise ValueError(f"Robust results must live under a '{RESULTS_ROOT_NAME}' folder")
    if "ten-floor" in parts or any("fair" in p and "retry" in p for p in parts):
        raise ValueError("Robust results must not be stored inside the 10f or 3f study folders")
    for parent in directory.parents:
        plan = parent / "plan.json"
        if plan.is_file():
            raise ValueError(f"Robust results must not be stored inside another plan folder ({parent})")
    return directory


def prepare(directory, stage):
    if stage not in STAGES:
        raise ValueError("stage must be pilot or main")
    document, frozen = preregistration()
    if stage == "main" and not frozen:
        raise ValueError(f"A main plan needs the frozen pre-registration ({PREREGISTRATION.name}, '{FROZEN_MARK}')")
    readiness = check_main_ready() if stage == "main" else None
    if stage == "main" and not readiness["ready"]:
        raise ValueError(f"Main plan refused: {json.dumps(readiness['checks'])} dirty={readiness['dirty_study_files']}")
    directory = check_output(directory)
    conditions, blocks = conditions_for(stage)
    schedule = build_schedule(stage)
    directory.mkdir(parents=True)
    plan = dict(schema_version="1.0", protocol_version=PROTOCOL, stage=stage, run_id=str(uuid4()),
                prepared_at=now(), status="prepared_not_executed", seed=SEEDS[stage], methods=list(METHODS),
                conditions=conditions, blocks=blocks, cells_planned=len(schedule), messages_per_cell=3,
                schedule=schedule, schedule_sha256=canonical_sha256(schedule),
                settings=SETTINGS, settings_sha256=canonical_sha256(SETTINGS),
                source_sha256=source_hashes(), environment=environment(),
                preregistration=PREREGISTRATION.name, preregistration_sha256=document, preregistration_frozen=frozen,
                completed={}, aborted=[], resumes=[],
                git_commit=readiness["checks"]["git_commit"] if readiness else git_state()["commit"],
                frozen_manifest=readiness["document_manifest"] if readiness else None,
                source_sha256_aggregate=canonical_sha256(source_hashes()),
                noncomparable_stop=NONCOMPARABLE_STOP,
                note=("pilot: mechanism checks only; never pooled with or used to predict the main study"
                      if stage == "pilot" else "main study"))
    atomic_json(directory / "plan.json", plan)
    return plan


# ---------------------------------------------------------------- cluster
@dataclass(frozen=True)
class RobustSettings(ClusterSettings):
    policy_json: str = ""
    hold_json: str = ""

    def arguments(self):
        return [*super().arguments(), "--policy-robust", self.policy_json,
                *(["--hold-robust", self.hold_json] if self.hold_json else [])]


def policy_for(method, settings):
    retry = settings["retry"]
    return RobustPolicy(method=method, primary_route=tuple(settings["primary_route"]),
                        backup_route=tuple(settings["backup_route"]), deadline_s=retry["deadline_seconds"],
                        attempt_reserve_s=retry["attempt_reserve_seconds"], pause_s=retry["pause_seconds"],
                        memory_ttl_s=retry["memory_ttl_seconds"])


def cluster_settings(method, settings, hold=None):
    hb = settings["heartbeat"]
    return RobustSettings(timeout=settings["node_hop_timeout_seconds"], heartbeat_interval=hb["interval_seconds"],
                          heartbeat_timeout=hb["timeout_seconds"], failure_threshold=hb["failure_threshold"],
                          recovery_threshold=hb["recovery_threshold"], state_ttl=hb["state_ttl_seconds"],
                          heartbeat_persistent=method == "exit_link" and hb["persistent"],
                          connect_timeout=settings["connect_timeout_seconds"],
                          policy_json=json.dumps(policy_for(method, settings).as_json(), sort_keys=True),
                          hold_json=json.dumps(hold, sort_keys=True) if hold else "")


class RobustCluster(LocalCluster):
    node_module = "exit_link_robust.node"
    evidence_events = False


def faulted_nodes(spec):
    return set(spec.get("nodes", [])) | ({spec["node"]} if "node" in spec else set()) | \
           ({spec["second"]} if "second" in spec else set())


# ---------------------------------------------------------------- one cell
async def run_cell(directory, cell, settings, conditions):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    name, method = cell["condition"], cell["method"]
    spec = conditions[name]
    kind = spec["kind"]
    offsets = settings["send_offsets_seconds"]["inflight" if kind == "inflight" else
                                               "info_lead" if kind == "info_lead" else "standard"]
    requests = [protocol.ReliableSend(source=SOURCE, destination=DESTINATION, payload="x" * settings["payload_bytes"],
                                      ttl=settings["ttl"], initial_route=settings["primary_route"],
                                      max_retries=settings["max_retries"]) for _ in range(3)]
    hold = (dict(node=spec["hold_node"], message_id=str(requests[0].message_id), seconds=settings["hold_seconds"])
            if "hold_node" in spec else None)
    faulted = faulted_nodes(spec)
    record = dict(**cell, condition_spec=spec, protocol_version=PROTOCOL, experiment_id=str(uuid4()),
                  profile=PROFILE, transport="real_tcp_loopback", started_at=now(), status="starting", comparable=False,
                  settings_used=dict(policy=policy_for(method, settings).as_json(), hold=hold,
                                     heartbeat_enabled=method == "exit_link", send_offsets_seconds=offsets),
                  intents=[r.model_dump(mode="json") for r in requests], messages=[], faults=[], restarts=[],
                  cleanup={})
    controls = ThreadPoolExecutor(max_workers=1, thread_name_prefix="robust-control")
    loop = asyncio.get_running_loop()
    tasks, cluster = [], None
    t0_future = loop.create_future()

    async def control(call, *args):
        return await loop.run_in_executor(controls, call, *args)

    async def kill(node, target, basis):
        def run():
            issued = time.perf_counter_ns()
            raw = cluster.kill(node)
            return dict(node=node, scheduled_perf_ns=target, issued_perf_ns=issued,
                        confirmed_perf_ns=time.perf_counter_ns(), raw=raw, schedule_basis=basis,
                        lateness_ms=(issued - target) / 1e6 if target else None)
        entry = await control(run)
        record["faults"].append(entry)
        return entry

    async def absolute_kill(node, offset, basis):
        t0 = await t0_future
        target = t0 + int(offset * 1e9)
        await at(target)
        return await kill(node, target, basis)

    async def restart(node, offset):
        t0 = await t0_future
        target = t0 + int(offset * 1e9)
        await at(target)

        def run():
            requested = time.perf_counter_ns()
            cluster.start(node)
            return dict(node=node, scheduled_perf_ns=target, requested_perf_ns=requested,
                        started_perf_ns=time.perf_counter_ns(), lateness_ms=(requested - target) / 1e6)
        record["restarts"].append(await control(run))

    async def send(request, offset, position):
        t0 = await t0_future
        target = t0 + int(offset * 1e9)
        await at(target)
        started = time.perf_counter_ns()
        row = dict(message_id=str(request.message_id), position=position, scheduled_perf_ns=target,
                   started_perf_ns=started, scheduling_lateness_ms=(started - target) / 1e6,
                   raw_response=None, ack_received=False, error=None)
        try:
            config = next(n for n in cluster.topology.nodes if n.id == SOURCE)
            response = await asyncio.wait_for(protocol.exchange(config.host, config.port, request,
                                                                settings["client_timeout_seconds"]),
                                              settings["client_timeout_seconds"])
            ack = validate_response(request, response)
            row.update(raw_response=response.model_dump(mode="json"), ack_received=ack is not None,
                       error=None if ack else dict(code=response.error.code, node=response.error.node,
                                                   detail=response.error.detail))
        except (OSError, ValueError, protocol.ProtocolError, TimeoutError) as exc:
            row["error"] = dict(code="client_" + type(exc).__name__, detail=str(exc))
        finally:
            row["completed_perf_ns"] = time.perf_counter_ns()
            row["client_elapsed_ms"] = (row["completed_perf_ns"] - started) / 1e6
            record["messages"].append(row)

    async def observation_end():
        t0 = await t0_future
        target = t0 + int(settings["observation_window_seconds"] * 1e9)
        record["scheduled_observation_end_perf_ns"] = target
        await at(target)
        actual = time.perf_counter_ns()
        record.update(observation_ended_perf_ns=actual, observation_end_lateness_ms=(actual - target) / 1e6)

    try:
        record["machine_tcp_before"] = await control(tcp_states)
        atomic_json(directory / "trial.json", record)
        cluster = await control(RobustCluster, directory / "p", 0.0, PROFILE, cluster_settings(method, settings, hold))
        started = time.perf_counter_ns()
        await control(cluster.start_all)
        if method == "exit_link":
            await cluster.wait_ready(timeout=60)
        else:
            for node in cluster.topology.nodes:
                if (await get_status(cluster.topology, node.id)).enabled:
                    raise AssertionError(f"{method} unexpectedly enabled the Heartbeat")
        record["startup_ms"] = (time.perf_counter_ns() - started) / 1e6
        tasks = [asyncio.create_task(send(r, o, p)) for p, (r, o) in enumerate(zip(requests, offsets))]
        if kind in ("single", "info_lead"):
            tasks.append(asyncio.create_task(absolute_kill(spec["node"], 0.0, "t0")))
        elif kind in ("double", "cut"):
            async def sequence():
                for node in spec["nodes"]:      # back to back from t0 (a cut set must be complete at once)
                    await absolute_kill(node, 0.0, "t0")
            tasks.append(asyncio.create_task(sequence()))
        elif kind == "second":
            tasks.append(asyncio.create_task(absolute_kill(spec["node"], 0.0, "t0")))
            tasks.append(asyncio.create_task(absolute_kill(spec["second"], spec["second_at"], f"t0+{spec['second_at']}s")))
        elif kind == "restart":
            tasks.append(asyncio.create_task(absolute_kill(spec["node"], 0.0, "t0")))
            tasks.append(asyncio.create_task(restart(spec["node"], spec["restart_at"])))
        tasks.append(asyncio.create_task(observation_end()))
        await asyncio.sleep(settings["warmup_seconds"])
        t0 = time.perf_counter_ns()
        record.update(status="running", t0_perf_ns=t0)
        t0_future.set_result(t0)
        if kind == "inflight":
            hold_node = spec["hold_node"]

            def wait_hold():
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    events = cluster.records(hold_node, "relay_wait", str(requests[0].message_id))
                    if events:
                        return events[-1]["benchmark_perf_ns"]
                    time.sleep(.005)
                raise TimeoutError(f"Missing {hold_node} relay_wait")
            trigger = await control(wait_hold)
            await kill(spec["node"], trigger, f"{hold_node}_relay_wait_event")
        await asyncio.gather(*tasks)
        lateness = [m["scheduling_lateness_ms"] for m in record["messages"]] + \
                   [f["lateness_ms"] for f in record["faults"] if f["schedule_basis"].startswith("t0")] + \
                   [r["lateness_ms"] for r in record["restarts"]] + [record.get("observation_end_lateness_ms")]
        record["timing_valid"] = all(v is not None and abs(v) <= settings["scheduling_tolerance_ms"] for v in lateness)
        record.update(status="completed", comparable=record["timing_valid"])
    except (asyncio.CancelledError, KeyboardInterrupt):
        record.update(status="interrupted", comparable=False)
        raise
    except Exception as exc:
        record.update(status="failed", comparable=False, error=dict(type=type(exc).__name__, detail=str(exc)[:2000]))
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if cluster is not None:
            restarted = {r["node"] for r in record["restarts"]}
            killed = {f["node"] for f in record["faults"]} - restarted
            record["unexpected_exits"] = {node: process.returncode for node, process in cluster.processes.items()
                                          if node not in killed and process.poll() is not None}
            if record["unexpected_exits"]:
                record["comparable"] = False
            try:
                await cluster.close()
                record["cleanup"]["normal_stop_confirmed"] = True
            except Exception as exc:
                record["cleanup"]["error"] = f"{type(exc).__name__}: {exc}"[:2000]
                record["comparable"] = False
                for process in cluster.processes.values():
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
            record["cleanup"]["all_owned_processes_exited"] = not cluster.alive_nodes()
            record["cleanup"]["owned_processes_spawned"] = len(cluster.history)
            record["cleanup"]["ports"] = await control(check_ports, cluster.topology)
            record["cleanup"]["all_ports_free"] = all(p["available"] for p in record["cleanup"]["ports"])
            if not (record["cleanup"].get("normal_stop_confirmed") and record["cleanup"]["all_owned_processes_exited"]
                    and record["cleanup"]["all_ports_free"]):
                record["comparable"] = False
            try:
                observe(record, cluster, faulted, settings, spec)
            except Exception as exc:  # an observation bug must never hide a cell
                record.update(comparable=False, observe_error=f"{type(exc).__name__}: {exc}"[:2000])
            record["machine_tcp_after"] = await control(tcp_states)
        controls.shutdown(wait=True)
        record["ended_at"] = now()
        atomic_json(directory / "trial.json", record)
    return record


# ---------------------------------------------------------------- observation (logs are never modified)
def map_arrival_to_attempt(arrival, attempts):
    """The attempt that produced an arrival, by its exact TTL reservation and route.

    Every attempt is sent with the TTL left after reserving all earlier attempts' hops, so the
    TTL each attempt starts with is unique; at N20 the TTL is that value minus the route's hops.
    Same-route retries (Fixed+Retry) are therefore told apart, unlike the 10f
    ``arrived_by_attempt`` which compared routes only."""
    matches = [a["attempt"] for a in attempts
               if a.get("route") == arrival.get("route") and a.get("ttl_sent") is not None
               and a["ttl_sent"] - (len(a["route"]) - 1) == arrival.get("ttl")]
    return (matches[0], "ttl_route_exact") if len(matches) == 1 else (None, f"ambiguous_or_missing:{len(matches)}")


def classify_messages(record, events, observable, deadline_ms):
    destination = [e for e in events if e.get("node") == DESTINATION and e.get("event") == "received"]
    cutoff = record.get("scheduled_observation_end_perf_ns")
    for row in record["messages"]:
        mid = row["message_id"]
        arrivals = sorted((e for e in destination if e.get("message_id") == mid), key=lambda e: e["benchmark_perf_ns"])
        on_time = [e for e in arrivals if cutoff is None or e["benchmark_perf_ns"] <= cutoff]
        first = on_time[0] if on_time else None
        first_ms = (first["benchmark_perf_ns"] - row["started_perf_ns"]) / 1e6 if first else None
        arrived = first_ms is not None and first_ms <= deadline_ms
        source = [e for e in events if e.get("node") == SOURCE and e.get("message_id") == mid]
        attempt_events = [e for e in source if e.get("event") == "robust_attempt"]
        result_events = {e["attempt"]: e for e in source if e.get("event") == "robust_attempt_result"}
        attempts, no_route = [], None
        for e in sorted(attempt_events, key=lambda e: e["attempt"]):
            if e.get("route") is None:          # a route decision, not a sent attempt
                no_route = dict(decision_attempt=e["attempt"], route_reason=e.get("route_reason"),
                                memory_before=e.get("memory_before"))
                continue
            r = result_events.get(e["attempt"], {})
            attempts.append(dict(attempt=e["attempt"], route=e.get("route"), ttl_sent=e.get("ttl_sent"),
                                 route_reason=e.get("route_reason"), memory_before=e.get("memory_before"),
                                 started_perf_ns=e["benchmark_perf_ns"], outcome=r.get("outcome"),
                                 reported_by=r.get("reported_by"), inference=r.get("inference"),
                                 ended_perf_ns=r.get("benchmark_perf_ns")))
        mapped, how = map_arrival_to_attempt(first, attempts) if first else (None, "no_arrival")
        delivery = next((e for e in source if e.get("event") == "delivery_result"), {})
        raw = row.get("raw_response") or {}
        ack_ok = bool(row["ack_received"] and raw.get("success") and row["client_elapsed_ms"] <= deadline_ms)
        row.update(
            primary_endpoint="success" if arrived else ("unknown" if not observable else "failure"),
            arrived_within_deadline=arrived, first_arrival_ms=first_ms,
            delivery_time_censored_ms=first_ms if arrived else None,
            arrived_late=bool(on_time) and not arrived, destination_received_count=len(arrivals),
            ack_within_deadline=ack_ok, attempts=attempts, attempt_count=len(attempts),
            failed_attempts=sum(1 for a in attempts if a["outcome"] not in (None, "ack")),
            first_attempt_success=bool(attempts) and attempts[0]["outcome"] == "ack",
            first_attempt_route_is_primary=bool(attempts) and attempts[0]["route"] == PRIMARY,
            no_route_decision=no_route,
            arrived_by_attempt=mapped, arrived_by_attempt_method=how,
            ack_attempt=len(attempts) if ack_ok else None,
            retry_failures=delivery.get("failures"), pre_retry_waits=delivery.get("pre_retry_waits"),
            memory_after=delivery.get("memory_after"),
            final_error=(row.get("error") or {}).get("code"))
        if len(arrivals) > 1:
            record.update(comparable=False, error=dict(type="duplicate_delivery", message_id=mid))


def c4_realization(record, events, spec, cluster):
    """Second-fault timeline of message 1 (kind 'second'): hold at the hold node, the absolute kill,
    the hold node's attempt to reach its next hop, and the arrival. Facts only; nothing excluded."""
    m1 = min(record["messages"], key=lambda m: m["position"])
    mid, hold_node, second = m1["message_id"], spec["hold_node"], spec["second"]
    waits = [e for e in events if e.get("node") == hold_node and e.get("message_id") == mid and e.get("event") == "relay_wait"]
    releases = [e for e in events if e.get("node") == hold_node and e.get("message_id") == mid and e.get("event") == "relay_release"]
    kill = next((f for f in record["faults"] if f["node"] == second), None)
    ports = {n.id: n.port for n in cluster.topology.nodes}
    sends = [e for e in events if e.get("node") == hold_node and e.get("message_id") == mid and e.get("event") == "send_attempt"]
    # TCP connects by the hold node from release until one hop timeout later (data and Heartbeat
    # connects are not distinguishable in this event; EXIT-LINK's Heartbeat reconnects appear too)
    hop_ns = int((1.5 + 0.1) * 1e9)
    connects = [e for e in events if e.get("node") == hold_node and e.get("event") == "benchmark_connect"
                and releases and releases[0]["benchmark_perf_ns"] <= e["benchmark_perf_ns"] <= releases[0]["benchmark_perf_ns"] + hop_ns]
    arrival = m1.get("first_arrival_ms")
    arrival_ns = m1["started_perf_ns"] + int(arrival * 1e6) if arrival is not None else None
    wait_ns = waits[0]["benchmark_perf_ns"] if waits else None
    release_ns = releases[0]["benchmark_perf_ns"] if releases else None
    t0 = record.get("t0_perf_ns")
    rel = lambda ns: round((ns - t0) / 1e6, 1) if ns is not None and t0 is not None else None
    next_node = waits[0].get("next_node") if waits else None
    held_attempt = None
    if waits:
        for a in m1.get("attempts", []):
            if a.get("route") == waits[0].get("route") and a.get("ttl_sent") is not None and \
                    a["ttl_sent"] - waits[0].get("hop_index", 0) == waits[0].get("ttl"):
                held_attempt = a["attempt"]
    to_next = [dict(t_ms=rel(e["benchmark_perf_ns"]), ok=e["ok"], error=e["error"], connect_ms=e["connect_ms"])
               for e in connects if next_node and e.get("port") == ports.get(next_node)]
    return dict(
        hold_node=hold_node, second_node=second, held=bool(waits), held_attempt=held_attempt,
        held_next_node=next_node, next_node_is_second=next_node == second if next_node else None,
        relay_wait_ms=rel(wait_ns), relay_release_ms=rel(release_ns),
        kill_scheduled_ms=rel(kill["scheduled_perf_ns"]) if kill else None,
        kill_issued_ms=rel(kill["issued_perf_ns"]) if kill else None,
        kill_confirmed_ms=rel(kill["confirmed_perf_ns"]) if kill else None,
        hold_node_send_attempt_ms=[rel(e["benchmark_perf_ns"]) for e in sends if waits and e["benchmark_perf_ns"] >= wait_ns],
        hold_node_connects_to_next_within_hop_timeout=to_next,
        message1_attempt1_on_primary=m1.get("first_attempt_route_is_primary"),
        message1_arrival_ms=rel(arrival_ns),
        kill_during_hold=bool(kill and wait_ns and release_ns and wait_ns <= kill["confirmed_perf_ns"] <= release_ns),
        kill_before_arrival=bool(kill and (arrival_ns is None or kill["confirmed_perf_ns"] < arrival_ns)),
        hop_timeouts_message1=[a for a in m1.get("attempts", []) if a.get("outcome") == "timeout"])


def observe(record, cluster, faulted, settings, spec):
    deadline_ms = settings["retry"]["deadline_seconds"] * 1000
    t0, cutoff = record.get("t0_perf_ns"), record.get("scheduled_observation_end_perf_ns")
    events, unreadable = [], []
    for entry in cluster.history:
        try:
            events.extend(read_events(cluster.directory / entry["log"]))
        except OSError as exc:
            unreadable.append(dict(log=entry["log"], error=str(exc)))
    observable = any(h["node"] == DESTINATION for h in cluster.history) and \
        not any(u["log"].startswith(DESTINATION + "-") for u in unreadable)
    record["destination_observation"] = dict(observable=observable, unreadable_logs=unreadable)
    classify_messages(record, events, observable, deadline_ms)
    initial = [e for e in events if e.get("event") == "robust_memory_initial"]
    record["memory_initial"] = dict(nodes_reporting=len(initial), all_empty=all(e.get("empty") for e in initial),
                                    source_empty=all(e.get("empty") for e in initial if e.get("node") == SOURCE))
    if not record["memory_initial"]["source_empty"]:
        record.update(comparable=False, error=dict(type="memory_not_empty_at_start"))
    window = [e for e in events if t0 is not None and cutoff and t0 <= e.get("benchmark_perf_ns", -1) <= cutoff]
    downs = [e for e in window if e.get("event") == "neighbor_down"]
    control = [e for e in window if e.get("event") == "benchmark_control_frame"]
    data = [e for e in window if e.get("event") == "benchmark_data_frame"]
    record["cost"] = dict(
        heartbeat_probes=sum(1 for e in window if e.get("event") == "benchmark_probe_attempt"),
        heartbeat_connections_opened=sum(1 for e in window if e.get("event") == "heartbeat_connection_opened"),
        control_frames=len(control), control_bytes=sum(e.get("bytes", 0) for e in control),
        data_frames=len(data), data_bytes=sum(e.get("bytes", 0) for e in data),
        error_frames=sum(1 for e in data if e.get("frame_type") == "error"),
        failed_attempts=sum(m.get("failed_attempts", 0) for m in record["messages"]),
        attempts=sum(m.get("attempt_count", 0) for m in record["messages"]))
    ports = {n.port: n.id for n in cluster.topology.nodes}
    connects = [dict(e, target=ports.get(e.get("port"))) for e in window if e.get("event") == "benchmark_connect"]
    ok = [e["connect_ms"] for e in connects if e["ok"]]
    restarted = {r["node"]: r for r in record["restarts"]}
    record["connects"] = dict(
        total=len(connects), ok=len(ok), failed=len(connects) - len(ok), ok_ms_p50=percentile(ok, .5),
        ok_ms_max=max(ok) if ok else None,
        failed_to_live_nodes=[dict(node=e["node"], target=e["target"], error=e["error"], ms=e["connect_ms"])
                              for e in connects if not e["ok"] and e["target"] not in faulted])
    for node, r in restarted.items():
        r["node_started_after_t0_ms"] = (r["started_perf_ns"] - t0) / 1e6
        later = sorted(e["benchmark_perf_ns"] for e in connects if e["target"] == node and e["ok"]
                       and e["benchmark_perf_ns"] >= r["requested_perf_ns"])
        r["first_ok_connect_after_restart_ms"] = (later[0] - t0) / 1e6 if later else None
    record["heartbeat"] = dict(
        neighbor_down=[dict(observer=e["node"], target=e.get("neighbor"),
                            detection_ms=e.get("detection_since_first_failure_ms"),
                            t_ms=(e["benchmark_perf_ns"] - t0) / 1e6) for e in downs],
        false_down=[dict(observer=e["node"], target=e.get("neighbor")) for e in downs
                    if e.get("neighbor") not in faulted and e.get("node") not in faulted])
    if spec["kind"] == "second":
        record["c4"] = c4_realization(record, events, spec, cluster)
    if spec["kind"] == "inflight":
        m1 = min(record["messages"], key=lambda m: m["position"])
        arrivals = [e for e in events if e.get("node") == DESTINATION and e.get("event") == "received"
                    and e.get("message_id") == m1["message_id"]]
        fault = record["faults"][0] if record["faults"] else None
        record["inflight"] = dict(trigger_after_t0_ms=(fault["scheduled_perf_ns"] - t0) / 1e6 if fault else None,
                                  kill_confirmed_after_t0_ms=(fault["confirmed_perf_ns"] - t0) / 1e6 if fault else None,
                                  fault_before_arrival=bool(fault and all(e["benchmark_perf_ns"] > fault["issued_perf_ns"]
                                                                          for e in arrivals)))
    record["outcome_counts"] = {k: sum(1 for m in record["messages"] if m.get("primary_endpoint") == k)
                                for k in ("success", "failure", "unknown")}


# ---------------------------------------------------------------- execution (checkpoint per cell)
MAX_REPLACEMENTS = 2
MIN_FREE_BYTES = 5 * 2**30


def cell_folders(directory, index):
    return sorted(p for p in Path(directory).glob(f"t{index:03}*") if p.is_dir()
                  and (p.name == f"t{index:03}" or p.name.startswith(f"t{index:03}-a")))


def validate(directory, resume=False):
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    if plan.get("protocol_version") != PROTOCOL or plan.get("stage") not in STAGES:
        raise ValueError(f"Not a {PROTOCOL} plan")
    if plan["source_sha256"] != source_hashes():
        raise ValueError("Source changed since prepare; the plan cannot run on different code")
    if plan["schedule_sha256"] != canonical_sha256(plan["schedule"]) or plan["schedule"] != build_schedule(plan["stage"], plan["seed"]):
        raise ValueError("Schedule modified after prepare")
    if plan["stage"] == "main":
        document, frozen = preregistration()
        if not frozen or document != plan["preregistration_sha256"]:
            raise ValueError("Pre-registration document changed or unfrozen since prepare")
        if document_manifest() != plan["frozen_manifest"] or frozen_values() != plan["frozen_manifest"]:
            raise ValueError("Code, settings, conditions or schedule differ from the frozen manifest")
    aborted = {a["folder"] for a in plan.get("aborted", [])}
    interrupted = []
    for index in range(len(plan["schedule"])):
        checkpoint = plan["completed"].get(str(index))
        folders = cell_folders(directory, index)
        if checkpoint:
            folder = directory / checkpoint["folder"]
            if file_sha256(folder / "trial.json") != checkpoint["sha256"]:
                raise RuntimeError(f"Completed cell {folder.name} modified")
            extra = [f.name for f in folders if f != folder and f.name not in aborted]
        else:
            extra = [f.name for f in folders if f.name not in aborted]
        interrupted.extend((index, name) for name in extra)
    if interrupted and not resume:
        raise RuntimeError(f"Interrupted cell folder(s) {[n for _, n in interrupted]}; restart with resume")
    return plan, interrupted


async def execute(directory, max_cells, resume=False, min_free_bytes=MIN_FREE_BYTES):
    import shutil
    directory = Path(directory).resolve()
    plan, interrupted = validate(directory, resume)
    conditions = plan["conditions"]
    if max_cells < 1 or (plan["stage"] == "pilot" and max_cells > len(plan["schedule"])):
        raise ValueError("max_cells out of range")
    if resume:
        plan["resumes"].append(dict(at=now(), interrupted=[n for _, n in interrupted]))
        for index, name in interrupted:
            plan["aborted"].append(dict(index=index, folder=name, reason="interrupted_before_checkpoint",
                                        detected_at=now(), orphan_processes=terminate(owned_orphans(directory / name))))
        atomic_json(directory / "plan.json", plan)
    executed = 0
    for index, cell in enumerate(plan["schedule"]):
        if str(index) in plan["completed"]:
            continue
        if sum(a["index"] == index for a in plan["aborted"]) > MAX_REPLACEMENTS:
            plan["status"] = "stopped_replacement_limit"
            atomic_json(directory / "plan.json", plan)
            raise RuntimeError(f"Schedule position {index} interrupted more than {MAX_REPLACEMENTS} times")
        if shutil.disk_usage(directory).free < min_free_bytes:
            plan["status"] = "paused_low_disk"
            atomic_json(directory / "plan.json", plan)
            break
        existing = cell_folders(directory, index)
        folder = directory / (f"t{index:03}" if not existing else f"t{index:03}-a{len(existing)}")
        result = await run_cell(folder, cell, plan["settings"], conditions)
        manifest = compress_logs(folder)
        plan["completed"][str(index)] = dict(
            folder=folder.name, experiment_id=result["experiment_id"], status=result["status"],
            comparable=result["comparable"], sha256=file_sha256(folder / "trial.json"),
            log_manifest_sha256=file_sha256(folder / "p" / "log_manifest.json"),
            gz_log_bytes=sum(m["gz_bytes"] for m in manifest), checkpointed_at=now())
        plan["status"] = "paused_at_cell_boundary"
        atomic_json(directory / "plan.json", plan)
        executed += 1
        done = list(plan["completed"].values())
        noncomparable = sum(not c["comparable"] for c in done)
        if len(done) >= NONCOMPARABLE_STOP["min_completed"] and noncomparable / len(done) > NONCOMPARABLE_STOP["max_rate"]:
            plan["status"] = "stopped_noncomparable_rate"
            plan["stopped"] = dict(at=now(), completed=len(done), noncomparable=noncomparable, rule=NONCOMPARABLE_STOP)
            atomic_json(directory / "plan.json", plan)
            break
        if result["status"] != "completed" or not result["cleanup"].get("all_owned_processes_exited") \
                or executed >= max_cells:
            break
    if len(plan["completed"]) == len(plan["schedule"]):
        plan["status"] = "completed"
        atomic_json(directory / "plan.json", plan)
    return plan


def completed_cells(directory):
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    cells, seen = {}, set()
    for key, checkpoint in plan["completed"].items():
        folder = directory / checkpoint["folder"]
        if file_sha256(folder / "trial.json") != checkpoint["sha256"]:
            raise RuntimeError(f"{folder.name} differs from its checkpoint")
        cell = json.loads((folder / "trial.json").read_text(encoding="utf-8"))
        if cell["experiment_id"] in seen or cell["experiment_id"] != checkpoint["experiment_id"]:
            raise RuntimeError(f"Duplicate or mismatched experiment id in {folder.name}")
        seen.add(cell["experiment_id"])
        cells[int(key)] = (folder, cell)
    return plan, cells
