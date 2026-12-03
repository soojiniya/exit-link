"""Single-worker adapter over the existing scenario and real TCP engines.

Scenario/catalog state and the bounded event stream live in this app's memory.
Owned subprocess logs and receiver version guards are written under data/measured.
"""
import asyncio
import errno
import json
import logging
from collections import deque
from contextlib import suppress
from uuid import uuid4

from exit_link.api.contracts import (BackendSnapshot, BuildingView, DeliveryObserved, ExperimentChanged,
    ExperimentView, FaultObserved, NetworkChanged, NetworkView, OwnedNode, RouteChanged, ScenarioChanged)
from exit_link.api.events import EventBus
from exit_link.api.security import ApiSettings, fail
from exit_link.evacuation.dashboard import FloorView, network_event, observe_network
from exit_link.evacuation.models import now_utc
from exit_link.evacuation.service import ScenarioSession
from exit_link.evacuation.transport import send_guidance
from exit_link.simulation.processes import LocalCluster, NodeStartError
from exit_link.topology.loader import load_building, load_communication
from exit_link.storage.archive import Archive, utc


def describe(exc):
    """Readable error text that is never empty (e.g. TimeoutError() has no message)."""
    message = str(exc)
    return type(exc).__name__ + (": " + message if message else "")


async def settle(task):
    """Wait until a cleanup task has finished, absorbing repeated cancellation.

    The task's own outcome is read by the caller with task.result(). Returns True when
    the caller was cancelled meanwhile, so it can re-raise after recording the outcome.
    """
    cancelled = False
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            cancelled = True
    return cancelled


def owned_processes_remain(cluster):
    """True while any owned process may still be running (unknown counts as running)."""
    alive = getattr(cluster, "alive_nodes", None)
    if callable(alive):
        try:
            return bool(alive())
        except Exception:
            return True
    processes = getattr(cluster, "processes", None)
    if processes is None:
        return True
    try:
        return any(process.poll() is None for process in processes.values())
    except Exception:
        return True


class Backend:
    def __init__(self, settings: ApiSettings):
        self.settings = settings
        # 3f keeps the original default loaders; other profiles read their own packaged data.
        profile = None if settings.profile == "3f" else settings.profile
        self.building, self.project_topology = load_building(profile=profile), load_communication(profile=profile)
        self.sessions = {}
        self.deliveries = deque(maxlen=512)
        self.bus = EventBus()
        self.network = NetworkView(topology=self.project_topology)
        self.experiment = ExperimentView(enabled=settings.experiments_enabled)
        self.cluster = None
        self.control_lock, self.observe_lock = asyncio.Lock(), asyncio.Lock()
        self.log_offsets = {}
        self.monitor_task = None
        self.inflight = 0
        self.archive = Archive(settings.database_path or settings.artifact_directory / "history.sqlite3", settings.persistence_enabled)
        self.archive_contexts, self.message_contexts = {}, {}
        # Cleanup failures of the currently owned cluster; a later successful retry
        # must not report the experiment as cleanly stopped.
        self.cleanup_errors = []

    def archive_context(self, experiment_id=None):
        experiment_id = str(experiment_id) if experiment_id else (str(self.experiment.experiment_id) if self.cluster else None)
        if not experiment_id:
            return {}
        context = self.archive_contexts.get(experiment_id)
        if context is None:
            return {}
        if str(self.experiment.experiment_id) == experiment_id:
            context["view"] = self.experiment_view().model_dump(mode="json")
            if self.cluster:
                context["topology"] = self.cluster.topology.model_dump(mode="json")
                context["conditions"] = {"poll_seconds": self.settings.poll_seconds,
                    "observation_timeout_seconds": self.settings.observation_timeout,
                    "relay_delay_seconds": self.cluster.relay_delay,
                    "processes": self.cluster.history.copy()}
        return context

    def publish(self, model, payload, source_key=None):
        event = self.bus.publish(model, payload)
        if event.type == "network.changed":
            return event
        if event.type == "experiment.changed" and payload.experiment_id:
            key = str(payload.experiment_id)
            self.archive_contexts.setdefault(key, {"experiment_id": key, "created_at": event.timestamp.isoformat(),
                "view": payload.model_dump(mode="json"), "conditions": {}, "topology": None})
            context = self.archive_context(key)
        elif event.type == "guidance.result":
            context = self.message_contexts.get(str(payload.message_id), {})
        else:
            context = self.archive_context()
        context = dict(context)
        if source_key:
            context["source_key"] = source_key
        self.archive.record("event", event.model_dump(mode="json"), context)
        return event

    def control_intent(self, action, node_id=None):
        record = {"action_id": str(uuid4()), "action": action, "node_id": node_id,
            "requested_at": utc(), "completed_at": None, "state": "requested",
            "details": {"fault_type": "owned_process_kill"} if action == "kill" else {}}
        context = self.archive_context(self.experiment.experiment_id)
        self.archive.record("control", record, context)
        return record

    def control_completed(self, record, error=None, **details):
        record.update(completed_at=utc(), state="failed" if error else "succeeded")
        record["details"].update(details)
        if error:
            record["details"]["error"] = error
        self.archive.record("control", record, self.archive_context(self.experiment.experiment_id))

    @property
    def topology(self):
        return self.cluster.topology if self.cluster else self.project_topology

    def building_view(self):
        return BuildingView(building=self.building, floors=[FloorView(floor=f,
            node_ids=[p.id for p in self.building.nodes if p.floor == f],
            corridor_ids=[p.id for p in self.building.nodes if p.floor == f and p.kind == "corridor"],
            stair_ids=[p.id for p in self.building.nodes if p.floor == f and p.kind == "stair"],
            exit_ids=[p.id for p in self.building.nodes if p.floor == f and p.kind == "exit"])
            for f in self.building.floors])

    def snapshot(self):
        return BackendSnapshot(stream_id=self.bus.stream_id, sequence=self.bus.sequence,
            scenarios=[session.snapshot() for session in self.sessions.values()], network=self.network,
            experiment=self.experiment_view(), deliveries=list(self.deliveries))

    def session(self, scenario_id):
        session = self.sessions.get(scenario_id)
        if session is None:
            fail("scenario_not_found", "Unknown scenario", 404)
        return session

    def writable_session(self, scenario_id, expected=None):
        session = self.session(scenario_id)
        if expected is not None and session.state.revision != expected:
            fail("revision_conflict", f"Current revision is {session.state.revision}", 409)
        if len(session.events) >= 2048:
            fail("scenario_limit", "Session event limit reached; create a new scenario", 409)
        return session

    def create_scenario(self, request):
        if len(self.sessions) >= 32:
            fail("scenario_limit", "At most 32 scenarios per server session", 409)
        session = ScenarioSession(self.building)
        session.update(request.hazards)
        for start in request.starts:
            session.plan(start)
        self.sessions[session.state.scenario_id] = session
        self.publish(ScenarioChanged, session.snapshot())
        for plan in session.plans.values():
            self.publish(RouteChanged, plan)
        return session.snapshot()

    def replace_hazards(self, scenario_id, request):
        session = self.writable_session(scenario_id, request.expected_revision)
        previous = session.state.revision
        result = session.update(request.hazards)
        if previous != session.state.revision:
            self.publish(ScenarioChanged, result)
            for plan in result.plans:
                self.publish(RouteChanged, plan)
        return result

    def plan(self, scenario_id, start):
        session = self.writable_session(scenario_id)
        existed = start in session.plans
        plan = session.plan(start)
        if not existed:
            self.publish(ScenarioChanged, session.snapshot())
            self.publish(RouteChanged, plan)
        return plan

    async def deliver(self, scenario_id, request):
        session = self.writable_session(scenario_id, request.expected_revision)
        known = {node.id for node in self.topology.nodes}
        if request.source_node not in known or request.destination_node not in known or request.source_node == request.destination_node:
            fail("invalid_nodes", "Use distinct known source and destination nodes", 422)
        if self.inflight >= 8:
            fail("delivery_limit", "At most 8 simultaneous guidance sends", 429)
        guidance = session.guidance(request.start_location, request.source_node, request.destination_node)
        self.publish(ScenarioChanged, session.snapshot())
        self.publish(RouteChanged, session.plans[request.start_location])
        context = self.archive_context()
        self.message_contexts[str(guidance.guidance_id)] = dict(context)
        self.archive.record("guidance", {"guidance": guidance.model_dump(mode="json"),
            "scenario": session.snapshot().model_dump(mode="json")}, context)
        topology = self.topology.model_copy(deep=True)
        self.inflight += 1
        try:
            delivery = await send_guidance(topology, guidance, ttl=request.ttl, max_retries=request.max_retries,
                                           timeout=request.timeout_seconds)
            session.record_delivery(delivery)
            self.deliveries.append(delivery)
            self.publish(DeliveryObserved, delivery)
            return delivery
        finally:
            self.inflight -= 1
            self.message_contexts.pop(str(guidance.guidance_id), None)

    def experiment_view(self):
        nodes = [] if self.cluster is None else [OwnedNode(node_id=node, pid=process.pid,
            running=process.poll() is None) for node, process in self.cluster.processes.items()]
        if self.cluster is not None:
            nodes.extend(OwnedNode(node_id=node, pid=process.pid, running=process.poll() is None)
                         for node, process in getattr(self.cluster, "starting", {}).values())
        return self.experiment.model_copy(update={"nodes": nodes}, deep=True)

    def experiment_changed(self, **changes):
        self.experiment = self.experiment.model_copy(update=changes)
        self.publish(ExperimentChanged, self.experiment_view())
        self.archive.record("config", {}, self.archive_context(self.experiment.experiment_id))

    def require_experiment(self):
        if not self.settings.experiments_enabled:
            fail("experiments_disabled", "Set EXIT_LINK_ENABLE_EXPERIMENTS=1 before starting the server", 403)

    async def start_experiment(self):
        self.require_experiment()
        async with self.control_lock:
            if self.cluster is not None:
                fail("experiment_exists", "Stop the owned experiment before starting another", 409)
            if self.inflight:
                fail("delivery_in_progress", "Wait for pending guidance results", 409)
            experiment_id = uuid4()
            self.experiment_changed(experiment_id=experiment_id, status="starting", last_error=None)
            action = self.control_intent("start")
            starter = None
            try:
                self.cluster = self.new_cluster(self.settings.artifact_directory / str(experiment_id))
                self.cleanup_errors = []
                self.reset_network()
                self.archive.record("config", {}, self.archive_context(experiment_id))
                # The worker thread cannot be cancelled. Keep a handle to it so that a
                # cancelled request still joins it before any cleanup touches processes.
                starter = asyncio.ensure_future(asyncio.to_thread(self.cluster.start_all))
                await asyncio.shield(starter)
                await self.cluster.wait_ready()
            except BaseException as exc:
                cancelled = isinstance(exc, asyncio.CancelledError)
                error = "CancelledError: experiment start was cancelled" if cancelled else describe(exc)
                # Cleanup runs to completion under control_lock even if cancelled again.
                cleanup = asyncio.ensure_future(self.abort_start(starter, action, error))
                cancelled = await settle(cleanup) or cancelled
                if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                    raise
                if cancelled:
                    raise asyncio.CancelledError()
                fail("experiment_start_failed", cleanup.result(), 503)
            self.experiment_changed(status="running")
            self.control_completed(action)
            await self.refresh_network()
            return self.experiment_view()

    def new_cluster(self, directory):
        if self.settings.profile == "3f":
            return LocalCluster(directory, relay_delay=0)
        # 10f: the same EXIT-LINK node configuration as the pre-registered 10f study
        # (persistent Heartbeat, state_ttl 6 s, connect limit 0.3 s, relay delay 0, conservative retry).
        # LIVE only: readiness retries a slow/refused status reply within the same 15 s limit
        # (api/live_readiness.py); the 10f study runner keeps TenFloorCluster unchanged.
        from exit_link.api.live_readiness import LiveTenFloorCluster
        return LiveTenFloorCluster(directory, "exit_link")

    async def abort_start(self, starter, action, error):
        """Join the start thread, then release every process it may have created."""
        if starter is not None:
            with suppress(BaseException):
                await starter  # the thread's own failure is already described by `error`
        owned = False
        if self.cluster:
            try:
                await self.cluster.close()
            except Exception as cleanup:
                error += "; cleanup: " + describe(cleanup)
                # Keep ownership only while a process may still run; stop_experiment retries.
                owned = owned_processes_remain(self.cluster)
                if owned:
                    self.__dict__.setdefault("cleanup_errors", []).append(error)
        if not owned:
            self.cluster = None
            self.cleanup_errors = []
            self.reset_network()
        self.experiment_changed(status="failed", last_error=error)
        self.control_completed(action, error=error)
        return error

    async def control_node(self, node_id, recover=False):
        self.require_experiment()
        async with self.control_lock:
            if self.cluster is None or self.experiment.status != "running":
                fail("experiment_not_running", "No running owned experiment", 409)
            if node_id not in self.cluster.processes:
                fail("node_not_found", "Unknown owned node", 404)
            process = self.cluster.processes[node_id]
            if (process.poll() is None) == recover:
                fail("node_state_conflict", "Node already has the requested process state", 409)
            action = self.control_intent("recover" if recover else "kill", node_id)
            cancelled = False
            try:
                if recover:
                    for attempt in range(3):
                        worker = asyncio.ensure_future(asyncio.to_thread(self.cluster.start, node_id))
                        cancelled |= await settle(worker)
                        try:
                            worker.result()
                            break
                        except NodeStartError as exc:
                            if cancelled:
                                raise
                            failure = exc.record["failure"]
                            # Retry only a proven bind conflict that has already cleared.
                            # Occupied/reserved endpoints and all other failures surface as 503.
                            conflict = failure["errno"] == errno.EADDRINUSE or failure["winerror"] == 10048
                            released = failure["port_evidence"]["bind"]["available"]
                            if not conflict or not released or attempt == 2:
                                raise
                            exc.record["retry_reason"] = "address_conflict_cleared_before_retry"
                else:
                    worker = asyncio.ensure_future(asyncio.to_thread(self.cluster.kill, node_id))
                    cancelled |= await settle(worker)
                    action["details"]["fault"] = worker.result()
            except BaseException as exc:
                message = describe(exc)
                self.control_completed(action, error=message, old_pid=process.pid)
                self.experiment_changed(last_error=message)
                if cancelled:
                    raise asyncio.CancelledError() from exc
                if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                    raise
                fail("node_control_failed", message, 503)
            self.experiment_changed(last_error=None)
            self.control_completed(action, old_pid=process.pid, current_pid=self.cluster.processes[node_id].pid)
            refresh = asyncio.ensure_future(self.refresh_network())
            cancelled |= await settle(refresh)
            refresh.result()
            if cancelled:
                raise asyncio.CancelledError()
            return self.experiment_view()

    def reset_network(self):
        self.network = NetworkView(topology=self.topology, configuration_source="owned_experiment" if self.cluster else "project")
        self.publish(NetworkChanged, self.network)

    async def stop_experiment(self):
        async with self.control_lock:
            if self.cluster is None:
                return self.experiment_view()
            self.experiment_changed(status="stopping")
            action = self.control_intent("stop")
            error, owned = None, False
            cluster = self.cluster
            # A cancelled stop request must not abandon a half-finished cleanup.
            closing = asyncio.ensure_future(cluster.close())
            cancelled = await settle(closing)
            earlier = self.__dict__.setdefault("cleanup_errors", [])
            task_failure = None
            try:
                closing.result()
                self.collect_logs(cluster)
                if earlier:
                    # Every process is confirmed gone now, but an earlier attempt failed:
                    # report the experiment's cleanup as failed, never as a clean stop.
                    error = "Cleanup completed on retry after an earlier failure: " + earlier[-1]
            except BaseException as exc:
                task_failure = exc
                # Cancellation of close itself is an unconfirmed cleanup, even if the
                # HTTP request remains active. Retain every live owned process.
                owned = owned_processes_remain(cluster)
                error = describe(exc)
            finally:
                if owned:
                    earlier.append(error)
                else:
                    self.cluster = None
                    self.cleanup_errors = []
                    self.reset_network()
                self.experiment_changed(status="failed" if error is not None else "stopped", last_error=error)
                self.control_completed(action, error=error)
            if isinstance(task_failure, (KeyboardInterrupt, SystemExit)):
                raise task_failure
            if cancelled or isinstance(task_failure, asyncio.CancelledError):
                raise asyncio.CancelledError()
            if error is not None:
                fail("experiment_cleanup_failed", error, 503)
            return self.experiment_view()

    def collect_logs(self, cluster):
        for entry in cluster.history:
            path = cluster.directory / entry["log"]
            # Read only complete, newly appended JSONL records. Gossip sequence changes
            # stay in raw evidence; state transitions and message events reach the UI.
            with path.open("rb") as handle:
                handle.seek(self.log_offsets.get(path, 0))
                while line := handle.readline():
                    if not line.endswith(b"\n"):
                        break
                    offset = handle.tell() - len(line)
                    self.log_offsets[path] = handle.tell()
                    try:
                        raw = json.loads(line)
                        if not isinstance(raw, dict):
                            raise ValueError("Process event must be a JSON object")
                    except (ValueError, UnicodeError) as exc:
                        # stdout and stderr share the owned process log. Native
                        # asyncio diagnostics are not JSON events and must not
                        # turn a confirmed normal shutdown into an HTTP 503.
                        # Keep the raw evidence and make the skipped offset visible.
                        logging.getLogger(__name__).warning(
                            "Non-event process log line retained at %s byte %s: %s",
                            path, offset, exc,
                            extra={"diagnostic_code": "process_log_non_event", "log_path": str(path), "byte_offset": offset})
                        continue
                    source_key = f"process:{self.experiment.experiment_id}:{entry['log']}:{entry['pid']}:{offset}"
                    if raw.get("event") == "heartbeat_config":
                        self.archive.record("process_config", raw, dict(self.archive_context(), source_key=source_key))
                        continue
                    if raw.get("event") == "state_updated":
                        continue
                    if raw.get("transport") == "tcp_loopback" and raw.get("observation_origin") == "real_process":
                        self.publish(FaultObserved, network_event(raw), source_key=source_key)

    async def refresh_network(self):
        async with self.observe_lock:
            cluster, topology = self.cluster, self.topology
            try:
                nodes = await observe_network(topology, self.settings.observation_timeout)
                # Discard observations from a cluster that has been replaced while awaiting I/O.
                if cluster is not self.cluster:
                    return self.network
                self.network = NetworkView(topology=topology, nodes=nodes, observation_status="observed",
                    observed_at=now_utc(), configuration_source="owned_experiment" if cluster else "project")
                if cluster:
                    self.collect_logs(cluster)
            except Exception as exc:
                self.network = self.network.model_copy(update={"observation_status": "error",
                    "monitor_error": type(exc).__name__ + ": " + str(exc)})
            self.publish(NetworkChanged, self.network)
            return self.network

    async def monitor(self):
        while True:
            await self.refresh_network()
            await asyncio.sleep(self.settings.poll_seconds)

    async def start(self):
        await self.archive.start()
        if self.settings.monitor_enabled:
            self.monitor_task = asyncio.create_task(self.monitor())

    async def close(self):
        if self.monitor_task:
            self.monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.monitor_task
        try:
            await self.stop_experiment()
        finally:
            await self.archive.close()
