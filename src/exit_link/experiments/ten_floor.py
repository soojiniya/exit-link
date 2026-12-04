"""ten_floor_v1: Fixed + Retry vs EXIT-LINK on the 10f profile (20 real TCP nodes, N1 -> N20).

Separate from the 3f studies on purpose: its own protocol name, settings, plan/trial
schema and output folder. Nothing here reads or writes fair_retry/aligned_v3 plans or
data, and the 3f engines (``aligned_v3``, ``fair_retry``) are not modified; only small
shared helpers are reused (``atomic_json``, ``check_ports``, ``validate_response``).

Only pilot plans can be prepared: the main study is not pre-registered yet.

Per message the trial records, independently:
* destination arrival (N20 ``received`` events, with the route that arrived) and
  whether arrival was observable at all;
* the sender's ACK, whether it came within the 6 s delivery deadline (only that
  counts as success), the attempt that carried it and the ACK's ``duplicate`` flag;
* every attempt's route/outcome, located vs unlocated failures and pre-retry waits;
and one outcome class: success_fresh_ack, success_duplicate_ack,
delivered_without_sender_ack, not_delivered or delivery_unknown.

Two different clocks, never mixed:
* delivery deadline (6 s, per message, from the source's receipt of the request):
  the retry budget and the success criterion. The source cuts any attempt still
  running at 6 s; the client waits up to 7.5 s only so that the source's full record
  (every attempt) always reaches it.
* observation window (9 s, per cell, from the fault anchor): how long destination
  arrivals are watched. An arrival after the deadline but inside the window is a
  delivery without a timely ACK, never a success.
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
PURPOSE = "ten_floor_fair_retry_pilot"   # pilot plans (stage "pilot")
PURPOSES = {"pilot": PURPOSE, "rehearsal": "ten_floor_main_rehearsal", "main": "ten_floor_main_study"}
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
STAGES = ("pilot", "rehearsal", "main")
MAX_REHEARSAL_BLOCKS = 5

SETTINGS = dict(
    profile=PROFILE, source=SOURCE, destination=DESTINATION, initial_route=INITIAL_ROUTE,
    ttl=48, max_retries=3, max_attempts=4, payload_bytes=256,
    client_timeout_seconds=7.5, observation_window_seconds=9, secondary_fault_or_restart_seconds=1,
    send_offsets_seconds=[.05, .8, 2.5], inflight_followup_seconds=[.8, 2.5], scheduling_tolerance_ms=100,
    warmup_seconds=.6, relay_delay_seconds=0.0,
    # Node-specific hold that lets an in-flight fault land while message 1 waits at N8.
    # Applied only in inflight cells, identically to both methods. mode "persistent": every
    # relay through N8 waits (all messages, all attempts); "first_transmission": only the
    # first relay through N8 (message 1, attempt 1). Fixed after the stage-5 pilot.
    inflight_hold=dict(node=INFLIGHT_HOLD_NODE, seconds=0.3, mode="first_transmission",
                       applies_to="inflight cells only, both methods",
                       trigger="N8 relay_wait of message 1 attempt 1 -> kill N10",
                       status="fixed_after_stage5_pilot"),
    # Forwarding TCP connect limit, identical for both methods (stage-5 pilot: normal loopback
    # connects <= 3.9 ms, 0 false failures; dead-node connects hang until this limit on Windows).
    node_hop_timeout_seconds=1.5, connect_timeout_seconds=0.3,
    heartbeat=dict(fixed_retry="disabled", exit_link="enabled_persistent_streams",
                   interval_seconds=.1, timeout_seconds=.15, failure_threshold=2, recovery_threshold=2,
                   state_ttl_seconds=6),
    retry_policy=dict(shared=dict(max_retries_after_first_attempt=3, retry_location="source_node_N1",
                                  retriable_errors=["connection_failed", "invalid_response", "timeout"],
                                  ttl_reservation="full_route_hops_before_every_attempt",
                                  deadline_seconds=6.0, attempt_reserve_seconds=1.5,
                                  attempt_cut_at_deadline=True,
                                  # baseline: fixed retries immediately, exit_link waits <= settle (adaptive)
                                  # equal_pause: both pause exactly equal_pause_seconds before every retry
                                  wait_mode="baseline", equal_pause_seconds=0.5),
                      fixed_retry=dict(route="initial_route_only", baseline_wait="none (immediate retry, as 3f)"),
                      exit_link=dict(route="heartbeat_link_state_conservative",
                                     exclusion="exactly_located_link_only (connection_failed/invalid_response)",
                                     timeout_handling="no_exclusion; wait <= settle_seconds for fresh state",
                                     baseline_wait="adaptive Heartbeat settle (information gathering)",
                                     settle_seconds=0.5, settle_poll_seconds=0.05)),
    faults=dict(single_failure=[PRIMARY_FAULT], sequential_failures=[PRIMARY_FAULT, SECOND_FAULT],
                restart=[PRIMARY_FAULT], no_route=list(NO_ROUTE_CUT)),
)
OUTCOMES = ("success_fresh_ack", "success_duplicate_ack", "delivered_without_sender_ack", "arrived_late",
            "not_delivered", "delivery_unknown")
FOREIGN_PROTOCOLS = ("fair_retry_v1", "aligned_v3", "study_v3", "main_study")

# Pre-registered main-study designs (stage-6 decision, 2026-12-01). A main or rehearsal plan
# can only be prepared from one of these; nothing in them can be overridden at prepare time.
ENDPOINTS = dict(
    primary="destination arrival (N20 'received') within 6 s of the client starting the send",
    secondary="sender ACK received by the client within 6 s of starting the send (source success)",
    recorded_separately=["duplicate ACK", "per-attempt routes", "retry count", "arrival after 6 s (late)",
                         "arrival after the 9 s window", "deadline cut-offs", "retries joining a pending duplicate"],
    late_arrival="arrival after 6 s is never a success; the 9 s window only detects late arrivals",
    unobservable="a message whose destination log is not observable is 'unknown', never 'not delivered'")
DESIGNS = dict(
    basic=dict(description="Basic comparison: 8 strata, Fixed+Retry vs EXIT-LINK, baseline retry waiting",
               strata=None, repetitions=20, seed=20261202, wait_mode="baseline"),
    supplementary_equal_pause=dict(description="Official supplementary comparison: restart before/inflight, "
                                               "both methods pause exactly 0.5 s before every retry",
                                   strata=[["restart", "before_send"], ["restart", "inflight"]],
                                   repetitions=20, seed=20261203, wait_mode="equal_pause"),
)


PREREGISTRATION = Path(__file__).resolve().parents[3] / "docs" / "ten-floor-main-study-design.md"


def preregistration_sha256():
    """SHA-256 of the pre-registration document (LF-normalised so a CRLF checkout hashes the same)."""
    if not PREREGISTRATION.is_file():
        return None
    return hashlib.sha256(PREREGISTRATION.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def design_settings(design):
    settings = json.loads(json.dumps(SETTINGS))
    settings["retry_policy"]["shared"]["wait_mode"] = DESIGNS[design]["wait_mode"]
    return settings


def validate_settings(settings):
    shared = settings["retry_policy"]["shared"]
    if settings["client_timeout_seconds"] < shared["deadline_seconds"] + 1.0:
        raise ValueError("The client must outwait the 6 s delivery deadline so no attempt record is lost")
    if settings["inflight_hold"]["mode"] not in ("persistent", "first_transmission"):
        raise ValueError("Unknown in-flight hold mode")
    if settings["observation_window_seconds"] < max(settings["send_offsets_seconds"]) + shared["deadline_seconds"]:
        raise ValueError("The observation window must cover every message's delivery deadline")
    return settings


def policy_for(method, settings=SETTINGS):
    shared, own = settings["retry_policy"]["shared"], settings["retry_policy"][method]
    return Policy10f(method=method, deadline_s=shared["deadline_seconds"], attempt_reserve_s=shared["attempt_reserve_seconds"],
                     wait_mode=shared["wait_mode"], equal_pause_s=shared["equal_pause_seconds"],
                     settle_s=own.get("settle_seconds", 0.5), settle_poll_s=own.get("settle_poll_seconds", 0.05))


@dataclass(frozen=True)
class TenFloorSettings(ClusterSettings):
    """ClusterSettings plus launcher-only arguments (stripped by node_10f)."""
    policy_json: str = ""
    hold_json: str = ""

    def arguments(self):
        return [*super().arguments(), "--policy-10f", self.policy_json,
                *(["--hold-10f", self.hold_json] if self.hold_json else [])]


def cluster_settings(method, settings=SETTINGS):
    heartbeat = settings["heartbeat"]
    return TenFloorSettings(timeout=settings["node_hop_timeout_seconds"], heartbeat_interval=heartbeat["interval_seconds"],
                            heartbeat_timeout=heartbeat["timeout_seconds"], failure_threshold=heartbeat["failure_threshold"],
                            recovery_threshold=heartbeat["recovery_threshold"], state_ttl=heartbeat["state_ttl_seconds"],
                            heartbeat_persistent=method == "exit_link", connect_timeout=settings["connect_timeout_seconds"],
                            policy_json=json.dumps(asdict(policy_for(method, settings)), sort_keys=True),
                            hold_json=json.dumps(dict(mode=settings["inflight_hold"]["mode"])))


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


def build_schedule(selected, repetitions, seed):
    """Paired blocks: block r holds one Fixed+Retry and one EXIT-LINK cell for every stratum.
    Strata order is shuffled per block; which method runs first in a stratum alternates
    across blocks from a seeded start, so each method runs first in half of the blocks."""
    rng = random.Random(seed)
    first = {tuple(s): rng.randrange(2) for s in selected}
    schedule = []
    for repetition in range(repetitions):
        order = [tuple(s) for s in selected]
        rng.shuffle(order)
        for condition, timing in order:
            methods = list(METHODS)
            if (first[condition, timing] + repetition) % 2:
                methods.reverse()
            for method in methods:
                schedule.append(dict(condition=condition, fault_timing=timing, method=method, repetition=repetition))
    return schedule


def schedule_sha256(schedule):
    return hashlib.sha256(json.dumps(schedule, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _write_plan(directory, stage, schedule, selected, settings, repetitions, seed, **extra):
    building, topology = load_building(profile=PROFILE), load_communication(profile=PROFILE)
    directory.mkdir(parents=True)
    plan = dict(schema_version="1.1", protocol_version=PROTOCOL, purpose=PURPOSES[stage], stage=stage,
                run_id=str(uuid4()), prepared_at=now(), status="prepared_not_executed", seed=seed,
                repetitions=repetitions, building_id=building.building_id, topology_id=topology.topology_id,
                profile=PROFILE, strata=[list(x) for x in selected], cells_planned=len(schedule), messages_per_cell=3,
                methods=list(METHODS), schedule=schedule, schedule_sha256=schedule_sha256(schedule),
                settings=json.loads(json.dumps(settings)), settings_sha256=hashlib.sha256(
                    json.dumps(settings, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                source_sha256=source_hashes(), completed={}, aborted=[], resumes=[], **extra)
    atomic_json(directory / "plan.json", plan)
    return plan


def prepare(directory, repetitions=2, seed=20261201, stage="pilot", only=None, settings=SETTINGS, variant="baseline",
            design=None):
    """Pilot plans only (free variants). Main and rehearsal plans: prepare_registered()."""
    validate_settings(settings)
    if stage != "pilot":
        raise ValueError("Main and rehearsal plans come only from prepare_registered() and a pre-registered design")
    if repetitions < 1 or repetitions > 20:
        raise ValueError("Pilot repetitions must be 1..20")
    directory = check_output(directory)
    selected = [s for s in strata() if only is None or s in only or s[0] in only]
    if not selected:
        raise ValueError("No strata selected")
    return _write_plan(directory, "pilot", build_schedule(selected, repetitions, seed), selected, settings,
                       repetitions, seed, variant=variant, design=design)


def registered_schedule(design):
    spec = DESIGNS[design]
    selected = [tuple(x) for x in spec["strata"]] if spec["strata"] else strata()
    return selected, build_schedule(selected, spec["repetitions"], spec["seed"])


def prepare_registered(directory, design, stage, blocks=None):
    """Main study (all pre-registered blocks) or rehearsal (the first <= 5 blocks of the same
    schedule). Nothing can be overridden: settings, strata, seed and order come from DESIGNS."""
    if design not in DESIGNS:
        raise ValueError(f"Unknown pre-registered design: {design}")
    if stage not in ("main", "rehearsal"):
        raise ValueError("stage must be main or rehearsal")
    spec = DESIGNS[design]
    selected, full = registered_schedule(design)
    if stage == "main":
        if blocks not in (None, spec["repetitions"]):
            raise ValueError("A main plan always contains every pre-registered block")
        schedule, repetitions = full, spec["repetitions"]
    else:
        if blocks is None or not 1 <= blocks <= MAX_REHEARSAL_BLOCKS:
            raise ValueError(f"A rehearsal uses 1..{MAX_REHEARSAL_BLOCKS} blocks")
        schedule, repetitions = [c for c in full if c["repetition"] < blocks], blocks
    settings = design_settings(design)
    validate_settings(settings)
    document = preregistration_sha256()
    if stage == "main" and document is None:
        raise ValueError(f"The pre-registration document {PREREGISTRATION.name} is required for a main plan")
    directory = check_output(directory)
    return _write_plan(directory, stage, schedule, selected, settings, repetitions, spec["seed"],
                       variant=design, design=spec["description"], registered_design=design,
                       registered_schedule_sha256=schedule_sha256(full), endpoints=ENDPOINTS,
                       preregistration=PREREGISTRATION.name, preregistration_sha256=document)


# ---------------------------------------------------------------- classification
def classify_message(row, destination_events, cutoff, destination_observable, deadline_ms=6000.0):
    """Independent arrival and ACK facts, then one outcome class (see module docstring).

    Both endpoints are measured from the client's send start (``started_perf_ns``), the same
    clock for both methods:
    * primary  ``arrived_within_deadline``: first N20 arrival <= 6 s after the send start;
    * secondary ``ack_within_deadline``: the source reported success AND the client had the
      ACK <= 6 s after the send start. A later ACK is recorded, never counted as success.
    Arrivals after 6 s but inside the 9 s window are ``arrived_late``; a message whose
    destination log cannot be observed is ``unknown`` for the primary endpoint.
    """
    arrivals = sorted((e for e in destination_events if e.get("event") == "received"
                       and e.get("message_id") == row["message_id"]), key=lambda e: e["benchmark_perf_ns"])
    on_time = [e for e in arrivals if cutoff is None or e["benchmark_perf_ns"] <= cutoff]
    raw = row.get("raw_response") or {}
    attempts = raw.get("attempts") or []
    node_elapsed = raw.get("elapsed_ms")
    start = row.get("started_perf_ns")
    deadline_ns = start + int(deadline_ms * 1e6) if start is not None else None
    first_arrival_ms = (arrivals[0]["benchmark_perf_ns"] - start) / 1e6 if arrivals and start is not None else None
    arrived_6s = bool(arrivals and deadline_ns is not None and arrivals[0]["benchmark_perf_ns"] <= deadline_ns)
    client_ms = row.get("client_elapsed_ms")
    within = bool(row.get("ack_received") and raw.get("success") and node_elapsed is not None
                  and node_elapsed <= deadline_ms and client_ms is not None and client_ms <= deadline_ms)
    ack = raw.get("ack") if within else None
    delivered = bool(on_time)
    if arrived_6s:
        observation = "observed"
    elif on_time:
        observation = "observed_late"
    elif arrivals:
        observation = "observed_after_window"
    elif destination_observable:
        observation = "not_observed"
    else:
        observation = "unobservable"
    if arrived_6s:
        primary = "success"
    elif observation == "unobservable":
        primary = "unknown"
    else:
        primary = "failure"
    arrived_routes = [e.get("route") for e in on_time]
    arrived_attempt = next((a["number"] for a in attempts for r in arrived_routes[:1] if a.get("route") == r), None)
    duplicate = bool(ack and ack.get("duplicate"))
    ack_attempt = attempts[-1]["number"] if ack and attempts else None
    if within:
        outcome = "success_duplicate_ack" if duplicate else "success_fresh_ack"
    elif arrived_6s:
        outcome = "delivered_without_sender_ack"
    elif observation in ("observed_late", "observed_after_window"):
        outcome = "arrived_late"
    elif observation == "not_observed":
        outcome = "not_delivered"
    else:
        outcome = "delivery_unknown"
    return dict(
        primary_endpoint=primary, arrived_within_deadline=arrived_6s, first_arrival_ms=first_arrival_ms,
        arrived_late=observation in ("observed_late", "observed_after_window"),
        ack_within_deadline=within, ack_after_deadline=bool(row.get("ack_received") and not within),
        source_elapsed_ms=node_elapsed, deadline_ms=deadline_ms,
        delivered_observed=delivered, destination_observation=observation, destination_received_count=len(arrivals),
        received_after_window_count=len(arrivals) - len(on_time), arrived_routes=arrived_routes,
        arrived_by_attempt=arrived_attempt, ack_attempt=ack_attempt, ack_duplicate=duplicate if ack else None,
        first_attempt_outcome=attempts[0]["outcome"] if attempts else None, attempt_count=len(attempts),
        attempts=[dict(number=a["number"], route=a["route"], outcome=a["outcome"], duration_ms=a["duration_ms"])
                  for a in attempts],
        new_delivery_via_retry=bool(within and not duplicate and ack_attempt and ack_attempt > 1),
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
        record["machine_tcp_before"] = await control(tcp_states)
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
            killed = {f["node"] for f in record["faults"]} - ({PRIMARY_FAULT} if record.get("restart") else set())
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
            observe(record, cluster, faulted, settings)
            record["machine_tcp_after"] = await control(tcp_states)
        controls.shutdown(wait=True)
        record["ended_at"] = now()
        atomic_json(directory / "trial.json", record)
    return record


def tcp_states():
    """Machine-wide TCP state counts (read-only; netstat on Windows, /proc on Linux)."""
    import os
    import subprocess
    states = Counter()
    try:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, timeout=20).stdout
            for line in out.decode("utf-8", "replace").splitlines():
                parts = line.split()
                if len(parts) == 5 and parts[0] == "TCP":
                    states[parts[3]] += 1
        else:
            names = {"01": "ESTABLISHED", "06": "TIME_WAIT", "0A": "LISTENING", "08": "CLOSE_WAIT"}
            for table in ("/proc/net/tcp", "/proc/net/tcp6"):
                if Path(table).exists():
                    for line in Path(table).read_text().splitlines()[1:]:
                        states[names.get(line.split()[3], line.split()[3])] += 1
    except (OSError, subprocess.SubprocessError) as exc:
        return dict(error=f"{type(exc).__name__}: {exc}")
    return dict(states)


def percentile(values, q):
    values = sorted(values)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, round(q * len(values) + 0.5) - 1))]


def attempt_windows(source_events, message_id):
    """perf_ns start of every attempt from the source's own route events."""
    starts = {}
    for e in source_events:
        if e.get("message_id") == message_id and e.get("event") in ("route_selected", "route_changed", "route_reused"):
            starts.setdefault(e.get("attempt"), e["benchmark_perf_ns"])
    return starts


def observe(record, cluster, faulted, settings=SETTINGS):
    """Post-cell reading of the node logs (never modifies them)."""
    deadline_ms = settings["retry_policy"]["shared"]["deadline_seconds"] * 1000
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
        row.update(classify_message(row, destination, cutoff, observable, deadline_ms))
        source_log = [e for e in events if e.get("node") == SOURCE and e.get("message_id") == row["message_id"]]
        result = next((e for e in source_log if e.get("event") == "delivery_result"), {})
        row["retry_failures"] = result.get("failures")
        row["pre_retry_waits"] = result.get("pre_retry_waits")
        # Did a retry join a still-pending earlier attempt (duplicate_pending) or hit a cached ACK?
        starts = attempt_windows(source_log, row["message_id"])
        duplicates = [e for e in events if e.get("message_id") == row["message_id"]
                      and e.get("event") in ("duplicate_pending", "duplicate")]
        consumed = 0
        for attempt in row["attempts"]:
            start = starts.get(attempt["number"])
            end = start + int(attempt["duration_ms"] * 1e6) + 5_000_000 if start is not None else None
            hits = [e for e in duplicates if start is not None and start <= e["benchmark_perf_ns"] <= end]
            attempt["joined_pending_at"] = sorted({e["node"] for e in hits if e["event"] == "duplicate_pending"})
            attempt["served_from_cache_at"] = sorted({e["node"] for e in hits if e["event"] == "duplicate"})
            if attempt["number"] > 1 and attempt["joined_pending_at"] and attempt["outcome"] != "ack":
                consumed += 1
        row["retries_consumed_by_pending_duplicate"] = consumed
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
    ports = {n.port: n.id for n in cluster.topology.nodes}
    connects = [dict(e, target=ports.get(e.get("port"))) for e in window if e.get("event") == "benchmark_connect"]
    ok = [e["connect_ms"] for e in connects if e["ok"]]
    to_alive_failed = [e for e in connects if not e["ok"] and e["target"] not in faulted]
    record["connects"] = dict(
        total=len(connects), ok=len(ok), ok_ms_p50=percentile(ok, .5), ok_ms_p99=percentile(ok, .99),
        ok_ms_max=max(ok) if ok else None,
        failed_to_faulted=[dict(target=e["target"], error=e["error"], ms=e["connect_ms"]) for e in connects
                           if not e["ok"] and e["target"] in faulted][:50],
        failed_to_live_nodes=[dict(node=e["node"], target=e["target"], error=e["error"], ms=e["connect_ms"])
                              for e in to_alive_failed])
    for entry in record["faults"]:
        acked = [m for m in record["messages"] if m["ack_received"] and m["completed_perf_ns"] >= entry["confirmed_perf_ns"]]
        entry["first_ack_after_fault_ms"] = min((m["completed_perf_ns"] - entry["confirmed_perf_ns"]) / 1e6 for m in acked) if acked else None
    if record.get("fault_timing") == "inflight" and record["faults"]:
        first = record["messages"] and min(record["messages"], key=lambda m: m["position"])
        arrivals = [e for e in destination if e.get("event") == "received" and first and e.get("message_id") == first["message_id"]]
        if any(e["benchmark_perf_ns"] < record["faults"][0]["issued_perf_ns"] for e in arrivals):
            record.update(comparable=False, timing_valid=False, error=dict(type="schedule_deviation", detail="Fault after delivery"))


# ---------------------------------------------------------------- execution
MAX_REPLACEMENTS = 2          # per schedule position, only for cells interrupted before their checkpoint
MIN_FREE_BYTES = 5 * 2**30    # pause at a cell boundary below 5 GiB free


def cell_folders(directory, index):
    """Every folder ever created for one schedule position: tNNN, tNNN-a1, tNNN-a2, ..."""
    directory = Path(directory)
    return sorted(p for p in directory.glob(f"t{index:03}*") if p.is_dir()
                  and (p.name == f"t{index:03}" or p.name.startswith(f"t{index:03}-a")))


def next_folder(directory, index):
    existing = cell_folders(directory, index)
    return Path(directory) / (f"t{index:03}" if not existing else f"t{index:03}-a{len(existing)}")


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate(directory, resume=False):
    """Check a plan before (re)starting. Completed cells must be byte-identical to their
    checkpoints. A folder with no checkpoint means a cell was interrupted: without
    ``resume`` this refuses; with ``resume`` the caller records it as aborted."""
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    stage = plan.get("stage")
    if plan.get("protocol_version") != PROTOCOL or stage not in STAGES or plan.get("purpose") != PURPOSES[stage]:
        raise ValueError("Not a ten_floor_v1 plan")
    if plan["source_sha256"] != source_hashes():
        raise ValueError("Source changed since prepare; the plan cannot run on different code")
    if plan.get("schedule_sha256") and plan["schedule_sha256"] != schedule_sha256(plan["schedule"]):
        raise ValueError("Schedule modified after prepare")
    if stage in ("main", "rehearsal"):
        _, full = registered_schedule(plan["registered_design"])
        if schedule_sha256(full) != plan["registered_schedule_sha256"]:
            raise ValueError("Pre-registered schedule changed")
        if plan.get("preregistration_sha256") is not None and plan["preregistration_sha256"] != preregistration_sha256():
            raise ValueError("Pre-registration document changed since prepare")
    aborted = {a["folder"] for a in plan.get("aborted", [])}
    interrupted = []
    for index in range(len(plan["schedule"])):
        checkpoint = plan["completed"].get(str(index))
        folders = cell_folders(directory, index)
        if checkpoint:
            folder = directory / checkpoint.get("folder", f"t{index:03}")
            if file_sha256(folder / "trial.json") != checkpoint["sha256"]:
                raise RuntimeError(f"Completed cell {folder.name} modified")
            if checkpoint.get("log_manifest_sha256") and \
                    file_sha256(folder / "p" / "log_manifest.json") != checkpoint["log_manifest_sha256"]:
                raise RuntimeError(f"Completed cell {folder.name} logs modified")
            extra = [f.name for f in folders if f != folder and f.name not in aborted]
        else:
            extra = [f.name for f in folders if f.name not in aborted]
        if extra:
            interrupted.extend((index, name) for name in extra)
    if interrupted and not resume:
        raise RuntimeError(f"Interrupted cell folder(s) {[n for _, n in interrupted]} have no checkpoint; they are "
                           "never replayed in place. Restart with resume to record them as aborted and continue.")
    return plan, interrupted


def owned_orphans(folder):
    """PIDs of node processes started for this cell folder (their command line holds the
    cell's topology path). Only those are ever terminated; nothing else is touched."""
    import os
    import subprocess
    marker = str(Path(folder).resolve() / "p")
    pids = []
    if os.name == "nt":
        script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                  "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=60)
        lines = out.stdout.decode("utf-8", "replace").splitlines()
    else:
        lines = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
                except OSError:
                    continue
                lines.append(f"{entry.name}\t{command}")
    for line in lines:
        pid, _, command = line.partition("\t")
        if marker in command and "exit_link" in command and pid.strip().isdigit():
            pids.append(int(pid))
    return pids


def terminate(pids):
    import os
    import signal
    result = {}
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)  # TerminateProcess on Windows
            result[pid] = "terminated"
        except OSError as exc:
            result[pid] = f"{type(exc).__name__}: {exc}"
    return result


def compress_logs(cell_folder):
    """Losslessly gzip every node log of a finished cell and record the original hashes;
    the plain file is removed only after the compressed copy decompresses to the same bytes."""
    import gzip
    folder = Path(cell_folder) / "p"
    manifest = []
    for log in sorted(folder.glob("*.jsonl")):
        raw = log.read_bytes()
        target = log.with_name(log.name + ".gz")
        with gzip.open(target, "wb", compresslevel=6) as handle:
            handle.write(raw)
        if gzip.decompress(target.read_bytes()) != raw:
            raise RuntimeError(f"Compression check failed for {log}")
        manifest.append(dict(log=log.name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                             gz=target.name, gz_bytes=target.stat().st_size, gz_sha256=file_sha256(target)))
        log.unlink()
    atomic_json(folder / "log_manifest.json", dict(compression="gzip-6, verified lossless", logs=manifest))
    return manifest


async def execute(directory, max_cells, resume=False, min_free_bytes=MIN_FREE_BYTES):
    """Run pending cells in schedule order, one checkpoint per cell. Never re-runs a completed
    cell. With ``resume``: an interrupted cell's folder is kept, its owned orphan processes are
    stopped, it is recorded as aborted, and that schedule position runs again in a new folder."""
    import shutil
    if not 1 <= max_cells <= 400:
        raise ValueError("max_cells must be 1..400")
    directory = Path(directory).resolve()
    plan, interrupted = validate(directory, resume)
    if resume:
        plan.setdefault("resumes", []).append(dict(at=now(), interrupted=[n for _, n in interrupted]))
        for index, name in interrupted:
            folder = directory / name
            trial = folder / "trial.json"
            status = None
            if trial.exists():
                try:
                    status = json.loads(trial.read_text(encoding="utf-8")).get("status")
                except ValueError:
                    status = "unreadable"
            orphans = owned_orphans(folder)
            plan.setdefault("aborted", []).append(dict(
                index=index, folder=name, reason="interrupted_before_checkpoint", trial_status=status,
                detected_at=now(), orphan_processes=terminate(orphans)))
        atomic_json(directory / "plan.json", plan)
    executed = 0
    for index, spec in enumerate(plan["schedule"]):
        if str(index) in plan["completed"]:
            continue
        if sum(a["index"] == index for a in plan.get("aborted", [])) > MAX_REPLACEMENTS:
            plan["status"] = "stopped_replacement_limit"
            atomic_json(directory / "plan.json", plan)
            raise RuntimeError(f"Schedule position {index} was interrupted more than {MAX_REPLACEMENTS} times")
        if shutil.disk_usage(directory).free < min_free_bytes:
            plan["status"] = "paused_low_disk"
            atomic_json(directory / "plan.json", plan)
            break
        folder = next_folder(directory, index)
        cell = await run_cell(folder, spec, plan["settings"])
        manifest = compress_logs(folder)
        plan["completed"][str(index)] = dict(
            folder=folder.name, experiment_id=cell["experiment_id"], status=cell["status"], comparable=cell["comparable"],
            sha256=file_sha256(folder / "trial.json"), log_manifest_sha256=file_sha256(folder / "p" / "log_manifest.json"),
            raw_log_bytes=sum(m["bytes"] for m in manifest), gz_log_bytes=sum(m["gz_bytes"] for m in manifest),
            checkpointed_at=now())
        plan["status"] = "paused_at_cell_boundary"
        atomic_json(directory / "plan.json", plan)
        executed += 1
        if cell["status"] != "completed" or not cell["cleanup"].get("all_owned_processes_exited") or executed >= max_cells:
            break
    if len(plan["completed"]) == len(plan["schedule"]):
        plan["status"] = "completed"
        atomic_json(directory / "plan.json", plan)
    return plan


def completed_cells(directory):
    """Exactly one record per schedule position: the checkpointed folder. Aborted folders are
    listed separately and never counted; hashes and experiment IDs are verified."""
    directory = Path(directory)
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    cells, seen = {}, set()
    for key, checkpoint in plan["completed"].items():
        folder = directory / checkpoint.get("folder", f"t{int(key):03}")
        if file_sha256(folder / "trial.json") != checkpoint["sha256"]:
            raise RuntimeError(f"{folder.name} differs from its checkpoint")
        cell = json.loads((folder / "trial.json").read_text(encoding="utf-8"))
        if cell["experiment_id"] in seen or cell["experiment_id"] != checkpoint["experiment_id"]:
            raise RuntimeError(f"Duplicate or mismatched experiment id in {folder.name}")
        seen.add(cell["experiment_id"])
        cells[int(key)] = (folder, cell)
    return plan, cells


def summarize(directory):
    """Small per-cell table for pilot review (not an analysis of the study)."""
    plan, cells = completed_cells(directory)
    rows = []
    for index, spec in enumerate(plan["schedule"]):
        if index not in cells:
            continue
        folder, cell = cells[index]
        rows.append(dict(cell=folder.name, **spec, status=cell["status"], comparable=cell["comparable"],
                         error=cell.get("error"), outcomes=[m.get("outcome") for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         attempts=[m.get("attempt_count") for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         latency_ms=[round(m["client_elapsed_ms"], 1) for m in sorted(cell["messages"], key=lambda m: m["position"])],
                         false_down=len((cell.get("heartbeat") or {}).get("false_down", [])),
                         cleanup_ok=cell["cleanup"].get("all_owned_processes_exited")))
    return rows


# ---------------------------------------------------------------- record audit (raw logs vs trial.json)
def cell_events(cell_directory):
    """Every node log of a cell, plain (*.jsonl) or losslessly compressed (*.jsonl.gz)."""
    import gzip
    events = []
    folder = Path(cell_directory) / "p"
    for log in sorted(folder.glob("*.jsonl")):
        events.extend(read_events(log))
    for log in sorted(folder.glob("*.jsonl.gz")):
        with gzip.open(log, "rt", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
    return events


def audit_cell(cell_directory):
    """Re-derive every recorded fact of one cell from the raw node logs and compare.
    Returns {"checks": n, "mismatches": [...], "failure_points": {...}}; never writes."""
    cell_directory = Path(cell_directory)
    record = json.loads((cell_directory / "trial.json").read_text(encoding="utf-8"))
    events = cell_events(cell_directory)
    cutoff = record.get("scheduled_observation_end_perf_ns")
    deadline_ms = record["settings_used"]["policy"]["deadline_s"] * 1000
    faulted = set(record.get("settings_used", {}).get("faulted", [])) or {f["node"] for f in record["faults"]}
    mismatches, checks, failure_points = [], 0, {}

    def check(name, message_id, recorded, derived):
        nonlocal checks
        checks += 1
        if recorded != derived:
            mismatches.append(dict(check=name, message_id=message_id, recorded=recorded, derived=derived))

    for m in record["messages"]:
        mid = m["message_id"]
        mine = [e for e in events if e.get("message_id") == mid]
        arrivals = sorted((e for e in mine if e.get("node") == DESTINATION and e.get("event") == "received"),
                          key=lambda e: e["benchmark_perf_ns"])
        on_time = [e for e in arrivals if cutoff is None or e["benchmark_perf_ns"] <= cutoff]
        check("destination_received_count", mid, m["destination_received_count"], len(arrivals))
        check("delivered_observed", mid, m["delivered_observed"], bool(on_time))
        arrived_6s = bool(arrivals and arrivals[0]["benchmark_perf_ns"] <= m["started_perf_ns"] + int(deadline_ms * 1e6))
        check("primary_arrival_within_6s_of_send_start", mid, m["arrived_within_deadline"], arrived_6s)
        check("arrived_routes", mid, m["arrived_routes"], [e.get("route") for e in on_time])
        result = next((e for e in mine if e.get("node") == SOURCE and e.get("event") == "delivery_result"), None)
        raw = m.get("raw_response")
        check("source_result_logged_iff_client_got_result", mid, raw is not None, result is not None)
        if result is not None and raw is not None:
            check("success_matches_source_log", mid, raw["success"], result["success"])
            check("attempt_routes_match_source_log", mid, [a["route"] for a in m["attempts"]],
                  [a["route"] for a in result["attempts"]])
            check("attempt_outcomes_match_source_log", mid, [a["outcome"] for a in m["attempts"]],
                  [a["outcome"] for a in result["attempts"]])
            check("ack_duplicate_matches_source_log", mid, bool(m.get("ack_duplicate")),
                  bool(result.get("ack_duplicate")) and result["success"] and result["elapsed_ms"] <= deadline_ms)
            check("secondary_ack_within_6s_of_send_start", mid, m["ack_within_deadline"],
                  bool(result["success"] and result["elapsed_ms"] <= deadline_ms
                       and (m["completed_perf_ns"] - m["started_perf_ns"]) / 1e6 <= deadline_ms
                       and m["completed_perf_ns"] <= (cutoff or 1 << 62)))
            routes = [e.get("route") for e in sorted(
                (e for e in mine if e.get("node") == SOURCE and e.get("event") in ("route_selected", "route_changed", "route_reused")),
                key=lambda e: e["benchmark_perf_ns"])]
            check("attempt_routes_match_route_events", mid, [a["route"] for a in m["attempts"]], routes)
        for failure in m.get("retry_failures") or []:
            if failure["code"] == "deadline_cut":
                continue
            reported = [e for e in mine if e.get("node") == failure["reported_by"] and e.get("event") == "error"
                        and e.get("code") == failure["code"]]
            check("reported_failure_exists_in_reporter_log", mid, True, bool(reported))
            if failure["location"] == "exact_link":
                check("exact_link_points_at_a_faulted_node", mid, True, failure["link"][1] in faulted)
        failure_points[mid] = sorted({(e["node"], e.get("code"), e.get("phase")) for e in mine
                                      if e.get("event") == "error" and e.get("node") != SOURCE}, key=str)
        if m["outcome"] == "not_delivered" or m["primary_endpoint"] == "failure":
            check("failure_only_when_destination_observable", mid, True,
                  record["destination_observation"]["observable"] and DESTINATION not in faulted)
        expected = ("success_duplicate_ack" if m.get("ack_duplicate") else "success_fresh_ack") if m["ack_within_deadline"] \
            else ("delivered_without_sender_ack" if m["arrived_within_deadline"] else
                  "arrived_late" if m["arrived_late"] else
                  "not_delivered" if m["destination_observation"] == "not_observed" else "delivery_unknown")
        check("outcome_class_consistent", mid, m["outcome"], expected)
    return dict(cell=cell_directory.name, checks=checks, mismatches=mismatches,
                failure_points={k: [list(x) for x in v] for k, v in failure_points.items()})


# ---------------------------------------------------------------- pilot report (same denominators for both methods)
def report(plan_directory):
    plan, cells = completed_cells(plan_directory)
    groups, excluded, order = {}, [], {}
    for index, spec in enumerate(plan["schedule"]):
        key = (spec["condition"], spec["fault_timing"], spec["method"])
        group = groups.setdefault(key, dict(cells_planned=0, cells_run=0, cells_comparable=0, messages=0,
                                            comparable_messages=0, outcomes=Counter(), comparable_outcomes=Counter(),
                                            delivered=0, ack_within_deadline=0, latency_success_ms=[],
                                            first_message_ms=[], attempts=[], retries_consumed_by_pending_duplicate=0,
                                            false_down=0, unexpected_exits=0, time_wait_before=[], time_wait_after=[],
                                            false_connect_failures=0, connect_ok_ms_max=[]))
        group["cells_planned"] += 1
        if index not in cells:
            continue
        folder, cell = cells[index]
        group["cells_run"] += 1
        comparable = bool(cell.get("comparable"))
        group["cells_comparable"] += comparable
        if not comparable:
            excluded.append(dict(cell=folder.name, **spec, status=cell.get("status"), error=cell.get("error"),
                                 cleanup_error=cell["cleanup"].get("error"), timing_valid=cell.get("timing_valid"),
                                 unexpected_exits=cell.get("unexpected_exits")))
        pair_position = 0 if index % 2 == 0 else 1  # schedule is written in method pairs
        for m in sorted(cell["messages"], key=lambda m: m["position"]):
            group["messages"] += 1
            group["outcomes"][m.get("outcome")] += 1
            if comparable:
                group["comparable_messages"] += 1
                group["comparable_outcomes"][m.get("outcome")] += 1
            group["delivered"] += bool(m.get("delivered_observed"))
            group["ack_within_deadline"] += bool(m.get("ack_within_deadline"))
            group["attempts"].append(m.get("attempt_count", 0))
            group["retries_consumed_by_pending_duplicate"] += m.get("retries_consumed_by_pending_duplicate", 0)
            if m.get("ack_within_deadline"):
                group["latency_success_ms"].append(m["client_elapsed_ms"])
                if m["position"] == 0:
                    group["first_message_ms"].append(m["client_elapsed_ms"])
                order.setdefault((spec["method"], pair_position), []).append(m["client_elapsed_ms"])
        group["false_down"] += len((cell.get("heartbeat") or {}).get("false_down", []))
        group["unexpected_exits"] += len(cell.get("unexpected_exits") or {})
        group["false_connect_failures"] += len((cell.get("connects") or {}).get("failed_to_live_nodes", []))
        if (cell.get("connects") or {}).get("ok_ms_max") is not None:
            group["connect_ok_ms_max"].append(cell["connects"]["ok_ms_max"])
        for side in ("before", "after"):
            value = (cell.get(f"machine_tcp_{side}") or {}).get("TIME_WAIT")
            if value is not None:
                group[f"time_wait_{side}"].append(value)

    def stats(values):
        return dict(n=len(values), p50=percentile(values, .5), p90=percentile(values, .9),
                    max=max(values) if values else None)
    rows = []
    for (condition, timing, method), g in groups.items():
        rows.append(dict(condition=condition, fault_timing=timing, method=method,
                         cells_planned=g["cells_planned"], cells_run=g["cells_run"], cells_comparable=g["cells_comparable"],
                         messages=g["messages"], ack_within_deadline=g["ack_within_deadline"], delivered=g["delivered"],
                         outcomes=dict(g["outcomes"]), comparable_messages=g["comparable_messages"],
                         comparable_outcomes=dict(g["comparable_outcomes"]),
                         success_latency_ms=stats(g["latency_success_ms"]), first_message_ms=stats(g["first_message_ms"]),
                         attempts_mean=round(sum(g["attempts"]) / len(g["attempts"]), 2) if g["attempts"] else None,
                         retries_consumed_by_pending_duplicate=g["retries_consumed_by_pending_duplicate"],
                         false_down=g["false_down"], unexpected_exits=g["unexpected_exits"],
                         false_connect_failures=g["false_connect_failures"],
                         connect_ok_ms_max=max(g["connect_ok_ms_max"]) if g["connect_ok_ms_max"] else None,
                         time_wait_before=[min(g["time_wait_before"], default=None), max(g["time_wait_before"], default=None)],
                         time_wait_after=[min(g["time_wait_after"], default=None), max(g["time_wait_after"], default=None)]))
    return dict(stage=plan.get("stage"), run_id=plan.get("run_id"), aborted=plan.get("aborted", []),
                variant=plan.get("variant"), design=plan.get("design"), strata=len(plan.get("strata", [])),
                repetitions=plan["repetitions"], cells_planned=len(plan["schedule"]),
                cells_run=sum(r["cells_run"] for r in rows), messages=sum(r["messages"] for r in rows),
                rows=sorted(rows, key=lambda r: (r["condition"], r["fault_timing"], r["method"])),
                excluded_cells=excluded,
                order_effect={f"{m}_{'first' if p == 0 else 'second'}_in_pair": stats(v) for (m, p), v in sorted(order.items())})
