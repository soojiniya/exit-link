"""ten_floor_v1: Fixed + Retry vs EXIT-LINK on the 10f profile (20 real TCP nodes, N1 -> N20).

Separate from the 3f studies on purpose: its own protocol name, settings, plan/trial
schema and output folder. Nothing here reads or writes fair_retry/aligned_v3 plans or
data, and the 3f engines (``aligned_v3``, ``fair_retry``) are not modified; only small
shared helpers are reused (``atomic_json``, ``check_ports``, ``validate_response``).

Only pilot plans can be prepared: the main study is not pre-registered yet.

Per message the trial records, independently:
* destination arrival (N20 ``received`` events, with the route that arrived) and
  whether arrival was observable at all;
* the sender's ACK (DeliveryResult within the client deadline and the window),
  the attempt that carried it and the ACK's ``duplicate`` flag;
* every attempt's route/outcome, located vs unlocated failures and pre-retry waits;
and one outcome class: success_fresh_ack, success_duplicate_ack,
delivered_without_sender_ack, not_delivered or delivery_unknown.
"""
import asyncio
import hashlib
import json
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from exit_link.communication import protocol
from exit_link.communication.client import get_status
from exit_link.experiments.aligned_v3 import validate_response
from exit_link.experiments.comparison import check_ports, now
from exit_link.experiments.retry_10f import METHODS, Policy10f
from exit_link.experiments.safety import atomic_json
from exit_link.simulation.processes import ClusterSettings, LocalCluster, read_events
from exit_link.topology.loader import load_building, load_communication

PROTOCOL = "ten_floor_v1"
PURPOSE = "ten_floor_fair_retry_pilot"
PROFILE = "10f"
SOURCE, DESTINATION = "N1", "N20"
INITIAL_ROUTE = ["N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20"]  # east riser, 10 hops
CONDITIONS = ("normal", "single_failure", "sequential_failures", "no_route", "restart")
# Fault plan per condition (all nodes are on or next to the initial route).
PRIMARY_FAULT = "N10"
SECOND_FAULT = "N12"             # the node the first EXIT-LINK detour uses (sequential_failures, +1 s)
NO_ROUTE_CUT = ("N9", "N10")     # a 2-node cut set: N1 and N20 end up in different partitions
INFLIGHT_HOLD_NODE = "N8"        # the hop before N10 on the initial route
PAYLOAD = "x" * 256
STAGES = ("pilot",)

SETTINGS = dict(
    profile=PROFILE, source=SOURCE, destination=DESTINATION, initial_route=INITIAL_ROUTE,
    ttl=48, max_retries=3, max_attempts=4, payload_bytes=256,
    client_timeout_seconds=6, observation_window_seconds=9, secondary_fault_or_restart_seconds=1,
    send_offsets_seconds=[.05, .8, 2.5], inflight_followup_seconds=[.8, 2.5], scheduling_tolerance_ms=100,
    warmup_seconds=.6, relay_delay_seconds=0.0,
    # Provisional (to be fixed by pilot runs): node-specific hold that lets an in-flight
    # fault land while message 1 waits at N8. Applied only in inflight cells, to both methods.
    inflight_hold=dict(node=INFLIGHT_HOLD_NODE, seconds=0.3, status="provisional_pilot_value"),
    node_hop_timeout_seconds=1.5, connect_timeout_seconds=None,
    heartbeat=dict(fixed_retry="disabled", exit_link="enabled_persistent_streams",
                   interval_seconds=.1, timeout_seconds=.15, failure_threshold=2, recovery_threshold=2,
                   state_ttl_seconds=6),
    retry_policy=dict(shared=dict(max_retries_after_first_attempt=3, retry_location="source_node_N1",
                                  retriable_errors=["connection_failed", "invalid_response", "timeout"],
                                  ttl_reservation="full_route_hops_before_every_attempt",
                                  deadline_seconds=6.0, attempt_reserve_seconds=1.5),
                      fixed_retry=dict(route="initial_route_only", backoff_seconds=0.0),
                      exit_link=dict(route="heartbeat_link_state_conservative",
                                     exclusion="exactly_located_link_only (connection_failed/invalid_response)",
                                     timeout_handling="no_exclusion; wait <= settle_seconds for fresh state",
                                     settle_seconds=0.5, settle_poll_seconds=0.05)),
    faults=dict(single_failure=[PRIMARY_FAULT], sequential_failures=[PRIMARY_FAULT, SECOND_FAULT],
                restart=[PRIMARY_FAULT], no_route=list(NO_ROUTE_CUT)),
)
OUTCOMES = ("success_fresh_ack", "success_duplicate_ack", "delivered_without_sender_ack", "not_delivered",
            "delivery_unknown")
FOREIGN_PROTOCOLS = ("fair_retry_v1", "aligned_v3", "study_v3", "main_study")


def policy_for(method, settings=SETTINGS):
    shared, own = settings["retry_policy"]["shared"], settings["retry_policy"][method]
    return Policy10f(method=method, deadline_s=shared["deadline_seconds"], attempt_reserve_s=shared["attempt_reserve_seconds"],
                     settle_s=own.get("settle_seconds", 0.5), settle_poll_s=own.get("settle_poll_seconds", 0.05),
                     fixed_backoff_s=own.get("backoff_seconds", 0.0))


@dataclass(frozen=True)
class TenFloorSettings(ClusterSettings):
    """ClusterSettings plus the launcher-only policy argument (stripped by node_10f)."""
    policy_json: str = ""

    def arguments(self):
        return [*super().arguments(), "--policy-10f", self.policy_json]


def cluster_settings(method, settings=SETTINGS):
    heartbeat = settings["heartbeat"]
    return TenFloorSettings(timeout=settings["node_hop_timeout_seconds"], heartbeat_interval=heartbeat["interval_seconds"],
                            heartbeat_timeout=heartbeat["timeout_seconds"], failure_threshold=heartbeat["failure_threshold"],
                            recovery_threshold=heartbeat["recovery_threshold"], state_ttl=heartbeat["state_ttl_seconds"],
                            heartbeat_persistent=method == "exit_link", connect_timeout=settings["connect_timeout_seconds"],
                            policy_json=json.dumps(asdict(policy_for(method, settings)), sort_keys=True))


class TenFloorCluster(LocalCluster):
    """20-node 10f cluster; relay delay is per node (0 everywhere unless a hold is set)."""
    node_module = "exit_link.experiments.node_10f"
    evidence_events = False

    def __init__(self, directory, method, settings=SETTINGS, holds=None):
        if method not in METHODS:
            raise ValueError(f"Unknown 10f method: {method}")
        self.relay_delays = dict(holds or {})
        super().__init__(directory, relay_delay=settings["relay_delay_seconds"], profile=PROFILE,
                         settings=cluster_settings(method, settings))
        self.base_relay_delay = settings["relay_delay_seconds"]

    def start(self, node_id):
        self.relay_delay = self.relay_delays.get(node_id, self.base_relay_delay)
        return super().start(node_id)


# ---------------------------------------------------------------- output safety
def check_output(directory):
    """Refuse any location inside or next to a 3f study plan; refuse existing folders."""
    directory = Path(directory).resolve()
    if directory.exists():
        raise FileExistsError(f"{directory} already exists; 10f results are never overwritten")
    for parent in [directory.parent, *directory.parent.parents]:
        if "fair-retry" in parent.name or "fair_retry" in parent.name:
            raise ValueError("10f results must not be stored inside a fair_retry folder")
        plan = parent / "plan.json"
        if plan.is_file():
            try:
                protocol_version = json.loads(plan.read_text(encoding="utf-8")).get("protocol_version")
            except (OSError, ValueError):
                protocol_version = "unreadable"
            if protocol_version != PROTOCOL:
                raise ValueError(f"10f results must not be stored inside another study ({protocol_version})")
    return directory


# ---------------------------------------------------------------- plan
def strata():
    return [(c, t) for c in CONDITIONS
            for t in (["none"] if c == "normal" else ["before_send"] if c == "no_route" else ["before_send", "inflight"])]


def source_hashes():
    root = Path(__file__).resolve().parents[1]
    return {p.relative_to(root.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.suffix in (".py", ".json")}


def prepare(directory, repetitions=2, seed=20261201, stage="pilot", only=None, settings=SETTINGS):
    """Paired, counterbalanced schedule (same rule as the 3f study), pilot only."""
    if stage not in STAGES:
        raise ValueError("Only pilot plans are allowed; the 10f main study is not pre-registered")
    if repetitions < 1 or repetitions > 20:
        raise ValueError("Pilot repetitions must be 1..20")
    directory = check_output(directory)
    selected = [s for s in strata() if only is None or s in only or s[0] in only]
    if not selected:
        raise ValueError("No strata selected")
    rng = random.Random(seed)
    first = {s: rng.randrange(2) for s in selected}
    schedule = []
    for repetition in range(repetitions):
        order = selected.copy()
        rng.shuffle(order)
        for condition, timing in order:
            methods = list(METHODS)
            if (first[condition, timing] + repetition) % 2:
                methods.reverse()
            for method in methods:
                schedule.append(dict(condition=condition, fault_timing=timing, method=method, repetition=repetition))
    building, topology = load_building(profile=PROFILE), load_communication(profile=PROFILE)
    directory.mkdir(parents=True)
    plan = dict(schema_version="1.0", protocol_version=PROTOCOL, purpose=PURPOSE, stage=stage, run_id=str(uuid4()),
                prepared_at=now(), status="prepared_not_executed", seed=seed, repetitions=repetitions,
                building_id=building.building_id, topology_id=topology.topology_id, profile=PROFILE,
                methods=list(METHODS), schedule=schedule, settings=json.loads(json.dumps(settings)),
                source_sha256=source_hashes(), completed={})
    atomic_json(directory / "plan.json", plan)
    return plan


# ---------------------------------------------------------------- classification
def classify_message(row, destination_events, cutoff, destination_observable):
    """Independent arrival and ACK facts, then one outcome class (see module docstring)."""
    arrivals = [e for e in destination_events if e.get("event") == "received" and e.get("message_id") == row["message_id"]]
    on_time = [e for e in arrivals if cutoff is None or e["benchmark_perf_ns"] <= cutoff]
    attempts = (row.get("raw_response") or {}).get("attempts") or []
    ack = (row.get("raw_response") or {}).get("ack") if row.get("ack_received") else None
    delivered = bool(on_time)
    if delivered:
        observation = "observed"
    elif arrivals:
        observation = "observed_after_window"
    elif destination_observable:
        observation = "not_observed"
    else:
        observation = "unobservable"
    arrived_routes = [e.get("route") for e in on_time]
    arrived_attempt = next((a["number"] for a in attempts for r in arrived_routes if a.get("route") == r), None)
    duplicate = bool(ack and ack.get("duplicate"))
    ack_attempt = attempts[-1]["number"] if ack and attempts else None
    if row.get("ack_received"):
        outcome = "success_duplicate_ack" if duplicate else "success_fresh_ack"
    elif delivered:
        outcome = "delivered_without_sender_ack"
    elif observation == "not_observed":
        outcome = "not_delivered"
    else:
        outcome = "delivery_unknown"
    return dict(
        delivered_observed=delivered, destination_observation=observation, destination_received_count=len(arrivals),
        received_after_window_count=len(arrivals) - len(on_time), arrived_routes=arrived_routes,
        arrived_by_attempt=arrived_attempt, ack_attempt=ack_attempt, ack_duplicate=duplicate if ack else None,
        first_attempt_outcome=attempts[0]["outcome"] if attempts else None, attempt_count=len(attempts),
        attempts=[dict(number=a["number"], route=a["route"], outcome=a["outcome"], duration_ms=a["duration_ms"])
                  for a in attempts],
        new_delivery_via_retry=bool(row.get("ack_received") and not duplicate and ack_attempt and ack_attempt > 1),
        outcome=outcome)


# ---------------------------------------------------------------- one cell
async def at(target_ns):
    while (remaining := target_ns - time.perf_counter_ns()) > 0:
        await asyncio.sleep(remaining / 1e9)


async def run_cell(directory, specification, settings=SETTINGS):
    """One cell: start 20 nodes, inject the planned faults, send 3 messages, observe 9 s,
    stop every owned process, then record everything in trial.json."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    condition, timing, method = specification["condition"], specification["fault_timing"], specification["method"]
    inflight = timing == "inflight"
    building, topology = load_building(profile=PROFILE), load_communication(profile=PROFILE)
    record = dict(**specification, protocol_version=PROTOCOL, experiment_id=str(uuid4()), profile=PROFILE,
                  building_id=building.building_id, topology_id=topology.topology_id,
                  transport="real_tcp_loopback", started_at=now(), status="starting", comparable=False,
                  settings_used=dict(cluster=asdict(cluster_settings(method, settings)),
                                     policy=asdict(policy_for(method, settings)),
                                     inflight_hold=settings["inflight_hold"] if inflight else None,
                                     ttl=settings["ttl"], max_retries=settings["max_retries"],
                                     initial_route=settings["initial_route"]),
                  messages=[], faults=[], scheduled_actions=[], cleanup={})
    holds = {settings["inflight_hold"]["node"]: settings["inflight_hold"]["seconds"]} if inflight else {}
    controls = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ten-floor-control")
    loop = asyncio.get_running_loop()
    tasks, cluster = [], None
    anchor_future, window_future = loop.create_future(), loop.create_future()
    faulted = list(settings["faults"].get(condition, []))

    async def control(call, *args):
        return await loop.run_in_executor(controls, call, *args)

    async def fault(node, target, basis):
        def kill():
            issued = time.perf_counter_ns()
            raw = cluster.kill(node)
            return dict(node=node, scheduled_perf_ns=target, issued_perf_ns=issued, confirmed_perf_ns=time.perf_counter_ns(),
                        raw=raw, schedule_basis=basis, lateness_ms=(issued - target) / 1e6)
        entry = await control(kill)
        record["faults"].append(entry)
        return entry

    async def send(request, offset, position):
        anchor = await (window_future if inflight and position == 0 else anchor_future)
        target = anchor + int(offset * 1e9)
        await at(target)
        started = time.perf_counter_ns()
        row = dict(message_id=str(request.message_id), position=position, scheduled_perf_ns=target, started_perf_ns=started,
                   scheduling_lateness_ms=(started - target) / 1e6, phase="inflight_fault" if inflight and position == 0 else
                   ("normal" if condition == "normal" else "after_fault"),
                   raw_response=None, ack_received=False, error=None, ack_route=None)
        try:
            config = next(n for n in cluster.topology.nodes if n.id == SOURCE)
            response = await asyncio.wait_for(protocol.exchange(config.host, config.port, request,
                                                                settings["client_timeout_seconds"]),
                                              settings["client_timeout_seconds"])
            ack = validate_response(request, response)
            row.update(raw_response=response.model_dump(mode="json"), ack_received=ack is not None,
                       ack_route=ack.route if ack else None,
                       error=None if ack else dict(code=response.error.code, node=response.error.node,
                                                   detail=response.error.detail))
        except (OSError, ValueError, protocol.ProtocolError, TimeoutError) as exc:
            row["error"] = dict(code="client_" + type(exc).__name__, detail=str(exc))
        finally:
            row["completed_perf_ns"] = time.perf_counter_ns()
            row["client_elapsed_ms"] = (row["completed_perf_ns"] - started) / 1e6
            record["messages"].append(row)

    async def secondary():
        anchor = await anchor_future
        target = anchor + int(settings["secondary_fault_or_restart_seconds"] * 1e9)
        await at(target)
        started = time.perf_counter_ns()
        record["scheduled_actions"].append(dict(scheduled_perf_ns=target, started_perf_ns=started,
                                                lateness_ms=(started - target) / 1e6))
        if condition == "sequential_failures":
            await fault(SECOND_FAULT, target, "anchor_plus_1s")
        else:
            def restart():
                requested = time.perf_counter_ns()
                cluster.start(PRIMARY_FAULT)
                return dict(node=PRIMARY_FAULT, scheduled_perf_ns=target, requested_perf_ns=requested,
                            worker_completed_perf_ns=time.perf_counter_ns(), lateness_ms=(requested - target) / 1e6)
            record["restart"] = await control(restart)

    async def observation_end():
        anchor = await anchor_future
        target = anchor + int(settings["observation_window_seconds"] * 1e9)
        record["scheduled_observation_end_perf_ns"] = target
        await at(target)
        actual = time.perf_counter_ns()
        record.update(observation_ended_perf_ns=actual, observation_end_lateness_ms=(actual - target) / 1e6)

    try:
        atomic_json(directory / "trial.json", record)
        cluster = await control(TenFloorCluster, directory / "p", method, settings, holds)
        started = time.perf_counter_ns()
        await control(cluster.start_all)
        if method == "exit_link":
            await cluster.wait_ready(timeout=60)
        else:
            for node in cluster.topology.nodes:
                if (await get_status(cluster.topology, node.id)).enabled:
                    raise AssertionError("Fixed + Retry unexpectedly enabled Heartbeat")
        record["startup_ms"] = (time.perf_counter_ns() - started) / 1e6
        requests = [protocol.ReliableSend(source=SOURCE, destination=DESTINATION, payload=PAYLOAD, ttl=settings["ttl"],
                                          initial_route=settings["initial_route"], max_retries=settings["max_retries"])
                    for _ in range(3)]
        record["intents"] = [r.model_dump(mode="json") for r in requests]
        atomic_json(directory / "trial.json", record)  # intents are durable before any timing anchor
        offsets = [0, *settings["inflight_followup_seconds"]] if inflight else settings["send_offsets_seconds"]
        tasks = [asyncio.create_task(send(r, o, p)) for p, (r, o) in enumerate(zip(requests, offsets))]
        if condition in ("sequential_failures", "restart"):
            tasks.append(asyncio.create_task(secondary()))
        tasks.append(asyncio.create_task(observation_end()))
        await asyncio.sleep(settings["warmup_seconds"])
        window = time.perf_counter_ns()
        record.update(status="running", window_start_perf_ns=window)
        window_future.set_result(window)
        if inflight:
            hold_node = settings["inflight_hold"]["node"]

            def wait_hold():
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    events = cluster.records(hold_node, "relay_wait", str(requests[0].message_id))
                    if events:
                        return events[-1]["benchmark_perf_ns"]
                    time.sleep(.005)
                raise TimeoutError(f"Missing {hold_node} relay_wait")
            trigger = await control(wait_hold)
            anchor = (await fault(PRIMARY_FAULT, trigger, f"{hold_node}_relay_wait_event"))["confirmed_perf_ns"]
        elif condition != "normal":
            entry = await fault(PRIMARY_FAULT, window, "window_start")
            if condition == "no_route":
                entry = await fault(NO_ROUTE_CUT[0], entry["confirmed_perf_ns"], f"{PRIMARY_FAULT}_confirmed")
            anchor = entry["confirmed_perf_ns"]
        else:
            anchor = window
        record["schedule_anchor_perf_ns"] = anchor
        anchor_future.set_result(anchor)
        await asyncio.gather(*tasks)
        lateness = [m["scheduling_lateness_ms"] for m in record["messages"]] + \
                   [f["lateness_ms"] for f in record["faults"] if f["schedule_basis"] != f"{INFLIGHT_HOLD_NODE}_relay_wait_event"] + \
                   [a["lateness_ms"] for a in record["scheduled_actions"]] + [record.get("observation_end_lateness_ms")]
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
            try:
                await cluster.close()
                record["cleanup"]["normal_stop_confirmed"] = True
            except Exception as exc:
                record["cleanup"]["error"] = f"{type(exc).__name__}: {exc}"[:2000]
                record["comparable"] = False
                for process in cluster.processes.values():  # last resort: only live handles this cell owns
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
            record["cleanup"]["all_owned_processes_exited"] = not cluster.alive_nodes()
            record["cleanup"]["owned_processes_spawned"] = len(cluster.history)
            record["cleanup"]["ports"] = await control(check_ports, cluster.topology)
            if not (record["cleanup"].get("normal_stop_confirmed") and record["cleanup"]["all_owned_processes_exited"]
                    and all(p["available"] for p in record["cleanup"]["ports"])):
                record["comparable"] = False
            observe(record, cluster, faulted)
        controls.shutdown(wait=True)
        record["ended_at"] = now()
        atomic_json(directory / "trial.json", record)
    return record


def observe(record, cluster, faulted):
    """Post-cell reading of the node logs (never modifies them)."""
    cutoff = record.get("scheduled_observation_end_perf_ns")
    begin = record.get("window_start_perf_ns")
    events, unreadable = [], []
    for entry in cluster.history:
        try:
            events.extend(read_events(cluster.directory / entry["log"]))
        except OSError as exc:
            unreadable.append(dict(log=entry["log"], error=str(exc)))
    destination = [e for e in events if e.get("node") == DESTINATION]
    destination_logs = [h for h in cluster.history if h.get("node") == DESTINATION or h["log"].startswith(DESTINATION + "-")]
    observable = bool(destination_logs) and not any(u["log"].startswith(DESTINATION + "-") for u in unreadable)
    record["destination_observation"] = dict(observable=observable, unreadable_logs=unreadable)
    for row in record["messages"]:
        if cutoff and row["completed_perf_ns"] > cutoff and row["ack_received"]:
            row.update(ack_received=False, ack_received_after_window=True)
        row.update(classify_message(row, destination, cutoff, observable))
        source_log = [e for e in events if e.get("node") == SOURCE and e.get("message_id") == row["message_id"]]
        result = next((e for e in source_log if e.get("event") == "delivery_result"), {})
        row["retry_failures"] = result.get("failures")
        row["pre_retry_waits"] = result.get("pre_retry_waits")
        if row["destination_received_count"] > 1:
            record.update(comparable=False, error=dict(type="duplicate_delivery"))
    record["outcome_counts"] = dict(Counter(m["outcome"] for m in record["messages"]))
    window = [e for e in events if begin is not None and cutoff and begin <= e.get("benchmark_perf_ns", -1) <= cutoff]
    downs = [e for e in window if e.get("event") == "neighbor_down"]
    record["heartbeat"] = dict(
        neighbor_down=[dict(observer=e["node"], target=e.get("neighbor"), detection_ms=e.get("detection_since_first_failure_ms"),
                            perf_ns=e["benchmark_perf_ns"]) for e in downs],
        false_down=[dict(observer=e["node"], target=e.get("neighbor")) for e in downs
                    if e.get("neighbor") not in faulted and e.get("node") not in faulted],
        neighbor_suspect_not_faulted=sum(1 for e in window if e.get("event") == "neighbor_suspect"
                                         and e.get("neighbor") not in faulted and e.get("node") not in faulted),
        probe_attempts=sum(1 for e in window if e.get("event") == "benchmark_probe_attempt"),
        connections_opened=sum(1 for e in window if e.get("event") == "heartbeat_connection_opened"))
    for entry in record["faults"]:
        acked = [m for m in record["messages"] if m["ack_received"] and m["completed_perf_ns"] >= entry["confirmed_perf_ns"]]
        entry["first_ack_after_fault_ms"] = min((m["completed_perf_ns"] - entry["confirmed_perf_ns"]) / 1e6 for m in acked) if acked else None
    if record.get("fault_timing") == "inflight" and record["faults"]:
        first = record["messages"] and min(record["messages"], key=lambda m: m["position"])
        arrivals = [e for e in destination if e.get("event") == "received" and first and e.get("message_id") == first["message_id"]]
        if any(e["benchmark_perf_ns"] < record["faults"][0]["issued_perf_ns"] for e in arrivals):
            record.update(comparable=False, timing_valid=False, error=dict(type="schedule_deviation", detail="Fault after delivery"))


# ---------------------------------------------------------------- execution
def validate(directory):
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    if plan.get("protocol_version") != PROTOCOL or plan.get("purpose") != PURPOSE:
        raise ValueError("Not a ten_floor_v1 plan")
    if plan.get("stage") not in STAGES:
        raise ValueError("Only pilot plans can run")
    if plan["source_sha256"] != source_hashes():
        raise ValueError("Source changed since prepare; prepare a new plan")
    for index in range(len(plan["schedule"])):
        folder = directory / f"t{index:03}"
        checkpoint = plan["completed"].get(str(index))
        if checkpoint:
            if hashlib.sha256((folder / "trial.json").read_bytes()).hexdigest() != checkpoint["sha256"]:
                raise RuntimeError(f"Completed cell t{index:03} modified")
        elif folder.exists():
            raise RuntimeError(f"Uncheckpointed cell t{index:03} exists; it is preserved and never replayed")
    return plan


async def execute(directory, max_cells):
    if not 1 <= max_cells <= 200:
        raise ValueError("max_cells must be 1..200")
    directory = Path(directory).resolve()
    plan = validate(directory)
    executed = 0
    for index, spec in enumerate(plan["schedule"]):
        if str(index) in plan["completed"]:
            continue
        cell = await run_cell(directory / f"t{index:03}", spec, plan["settings"])
        file = directory / f"t{index:03}" / "trial.json"
        plan["completed"][str(index)] = dict(experiment_id=cell["experiment_id"], status=cell["status"],
                                             comparable=cell["comparable"],
                                             sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        plan["status"] = "paused_at_cell_boundary"
        atomic_json(directory / "plan.json", plan)
        executed += 1
        if cell["status"] != "completed" or not cell["cleanup"].get("all_owned_processes_exited") or executed >= max_cells:
            break
    if len(plan["completed"]) == len(plan["schedule"]):
        plan["status"] = "completed"
        atomic_json(directory / "plan.json", plan)
    return plan


def summarize(directory):
    """Small per-cell table for pilot review (not an analysis of the study)."""
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    rows = []
    for index, spec in enumerate(plan["schedule"]):
        path = directory / f"t{index:03}" / "trial.json"
        if not path.exists():
            continue
        cell = json.loads(path.read_text(encoding="utf-8"))
        rows.append(dict(cell=f"t{index:03}", **spec, status=cell["status"], comparable=cell["comparable"],
                         error=cell.get("error"), outcomes=[m.get("outcome") for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         attempts=[m.get("attempt_count") for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         latency_ms=[round(m["client_elapsed_ms"], 1) for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         false_down=len((cell.get("heartbeat") or {}).get("false_down", [])),
                         cleanup_ok=cell["cleanup"].get("all_owned_processes_exited")))
    return rows
