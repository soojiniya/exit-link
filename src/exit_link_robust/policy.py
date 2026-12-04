"""Source retry policies of the robust study: Fixed+Retry, Backup-Route, Reactive-Reroute, EXIT-LINK.

All four share ONE bounded loop (attempts, TTL reservation, deadline, attempt reserve, the
retriable error set and the equal pause before every retry). Only two things differ:

* the route a method chooses before each attempt, and
* what a method may remember from its own failed attempts.

Information each method may use (enforced by the route functions' arguments; F/B/R never
receive the Heartbeat database and their node processes run without ``--resilient``):

=================  ============================================================================
fixed_retry        nothing: always the primary route P
backup_route       its own failed routes in this cell (route-level marks, expire after
                   ``memory_ttl_s``); precomputed P and B only
reactive_reroute   the static topology plus nodes/links it inferred from its own failure
                   responses in this cell (expire after ``memory_ttl_s``)
exit_link          the Heartbeat link-state database plus the exactly located failed links of
                   the current message (the unchanged 10f EXIT-LINK rule)
=================  ============================================================================

Reactive-Reroute inference from a failure response (reporter = node named in the response,
next hop = the node after the reporter on the attempted route):

* ``connection_failed`` whose detail is the connect-phase text naming that next hop
  ("Cannot establish TCP connection to <next hop>"): the next hop did not accept a TCP
  connection -> exclude that NODE.
* any other ``connection_failed`` (I/O after the connection was established) or
  ``invalid_response``: something between reporter and next hop failed, the next hop's state is
  unknown -> exclude only that LINK.
* ``timeout`` (or a response that cannot be tied to the route): the failure is not located ->
  exclude nothing. No node is ever guessed.

Memory lives only inside the source process. Every cell starts fresh node processes, so the
memory of a cell can never reach the next cell; the launcher logs the empty initial state.
"""
import asyncio
import time
from dataclasses import asdict, dataclass

import networkx as nx

from exit_link.communication.protocol import Ack, Attempt, DeliveryResult, ErrorResponse, Message, utc_now

METHODS = ("fixed_retry", "backup_route", "reactive_reroute", "exit_link")
RETRIABLE = frozenset({"connection_failed", "timeout", "invalid_response"})   # == reliable.py / retry_10f.py
LOCATED = frozenset({"connection_failed", "invalid_response"})              # reporter -> its next hop
CONNECT_PHASE_PREFIX = "Cannot establish TCP connection to "                # communication/node.py


@dataclass(frozen=True)
class RobustPolicy:
    method: str
    primary_route: tuple
    backup_route: tuple
    deadline_s: float = 6.0
    attempt_reserve_s: float = 1.5
    pause_s: float = 0.5
    memory_ttl_s: float = 6.0

    def __post_init__(self):
        if self.method not in METHODS:
            raise ValueError(f"Unknown robust method: {self.method}")
        if not 0 < self.attempt_reserve_s < self.deadline_s or self.pause_s < 0 or self.memory_ttl_s <= 0:
            raise ValueError("Invalid robust policy timing")
        p, b = tuple(self.primary_route), tuple(self.backup_route)
        if p[0] != b[0] or p[-1] != b[-1] or set(p[1:-1]) & set(b[1:-1]):
            raise ValueError("The backup route must share only the endpoints with the primary route")
        object.__setattr__(self, "primary_route", p)
        object.__setattr__(self, "backup_route", b)

    @classmethod
    def from_json(cls, fields):
        return cls(**{**fields, "primary_route": tuple(fields["primary_route"]),
                      "backup_route": tuple(fields["backup_route"])})

    def as_json(self):
        return dict(asdict(self), primary_route=list(self.primary_route), backup_route=list(self.backup_route))


class SourceMemory:
    """What B and R remember from their own failures inside one cell (one source process)."""

    def __init__(self, ttl_s, clock=time.monotonic):
        self.ttl_s, self.clock = ttl_s, clock
        self.routes, self.nodes, self.links = {}, {}, {}
        self.sequence = 0   # orders marks that share a clock tick (Windows monotonic ~15.6 ms)

    def _fresh(self, table):
        now = self.clock()
        for key in [k for k, t in table.items() if now - (t[0] if isinstance(t, tuple) else t) >= self.ttl_s]:
            del table[key]
        return table

    # Backup-Route: route-level marks, value = (clock, sequence)
    def mark_route_failed(self, route):
        self.sequence += 1
        self.routes[tuple(route)] = (self.clock(), self.sequence)

    def clear_route(self, route):
        self.routes.pop(tuple(route), None)

    def failed_routes(self):
        return dict(self._fresh(self.routes))

    # Reactive-Reroute: inferred node / link exclusions
    def exclude_node(self, node):
        self.nodes[node] = self.clock()

    def exclude_link(self, a, b):
        self.links[frozenset((a, b))] = self.clock()

    def excluded_nodes(self):
        return set(self._fresh(self.nodes))

    def excluded_links(self):
        return set(self._fresh(self.links))

    def snapshot(self):
        now = self.clock()
        return dict(routes={"-".join(r): round(now - t[0], 3) for r, t in self.failed_routes().items()},
                    nodes=sorted(self.excluded_nodes()),
                    links=sorted("-".join(sorted(link)) for link in self.excluded_links()))

    def empty(self):
        return not (self.failed_routes() or self.excluded_nodes() or self.excluded_links())


# ---------------------------------------------------------------- route choice (pure functions)
def links_of(route):
    return list(zip(route, route[1:]))


def route_fixed(policy):
    return list(policy.primary_route), "primary"


def route_backup(policy, memory):
    """First unmarked route in the order (P, B). Both marked: the one that failed longer ago."""
    failed = memory.failed_routes()
    for name, route in (("primary", policy.primary_route), ("backup", policy.backup_route)):
        if route not in failed:
            return list(route), name
    name, route = min((("primary", policy.primary_route), ("backup", policy.backup_route)),
                      key=lambda item: failed[item[1]])
    return list(route), name + "_least_recently_failed"


def static_graph(topology):
    graph = nx.Graph()
    graph.add_nodes_from(node.id for node in topology.nodes)
    graph.add_edges_from((edge.source, edge.target) for edge in topology.edges)
    return graph


def route_reactive(policy, topology, memory, source, destination):
    """P while it avoids every inferred exclusion; otherwise the static shortest path without them."""
    nodes, links = memory.excluded_nodes(), memory.excluded_links()
    primary = list(policy.primary_route)
    if not set(primary) & nodes and not {frozenset(l) for l in links_of(primary)} & links:
        return primary, "primary"
    if source in nodes or destination in nodes:
        return None, "no_route"
    graph = static_graph(topology)
    graph.remove_nodes_from(nodes)
    graph.remove_edges_from(tuple(link) for link in links if len(link) == 2)
    try:
        return nx.shortest_path(graph, source, destination), "recomputed"
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None, "no_route"


def route_exit(policy, topology, database, excluded, first_attempt):
    """Unchanged 10f EXIT-LINK rule (retry_10f.deliver_10f): initial route on the first attempt
    while the Heartbeat graph still supports it, otherwise the Heartbeat shortest path."""
    from exit_link.routing.communication import available_graph, choose_route
    if first_attempt:
        graph = available_graph(topology, database, excluded)
        if all(graph.has_edge(a, b) for a, b in links_of(policy.primary_route)):
            return list(policy.primary_route), "primary"
    route = choose_route(topology, database, policy.primary_route[0], policy.primary_route[-1], excluded)
    return (route, "heartbeat") if route is not None else (None, "no_route")


def reactive_inference(response, route):
    """What Reactive-Reroute may conclude from one failure response (see module docstring)."""
    if not isinstance(response, ErrorResponse) or response.node not in route[:-1]:
        return dict(kind="none", reason="not_on_route")
    position = route.index(response.node)
    next_hop = route[position + 1]
    if response.code == "connection_failed" and response.detail.startswith(CONNECT_PHASE_PREFIX + next_hop + " "):
        return dict(kind="node", node=next_hop, reporter=response.node, reason="connect_phase")
    if response.code in LOCATED:
        return dict(kind="link", link=[response.node, next_hop], reporter=response.node,
                    reason="io_phase" if response.code == "connection_failed" else "invalid_response")
    return dict(kind="none", reason="unlocated_" + response.code)


# ---------------------------------------------------------------- the shared bounded loop
POLICY: RobustPolicy | None = None      # bound by exit_link_robust.node in the child process
MEMORY: SourceMemory | None = None


async def deliver_robust(node, request, policy=None, memory=None):
    policy = policy or POLICY
    memory = memory or MEMORY
    if policy is None or memory is None:
        raise RuntimeError("robust policy is not bound")
    method = policy.method
    started = time.monotonic()
    deadline = started + policy.deadline_s
    attempts, excluded, failures, waits = [], set(), [], []
    remaining, calculation_ms = request.ttl, 0.0
    first_failure = None

    def error(code, detail):
        node.log("delivery_failed", message_id=str(request.message_id), code=code, detail=detail)
        return ErrorResponse(node=node.node_id, message_id=request.message_id, code=code, detail=detail)

    def finish(ack=None, failure=None):
        now = time.monotonic()
        result = DeliveryResult(
            message_id=request.message_id, source=request.source, destination=request.destination,
            success=ack is not None, ack=ack, error=failure, attempts=attempts,
            retries=max(0, len(attempts) - 1), ttl_remaining=remaining, elapsed_ms=(now - started) * 1000,
            route_calculation_ms=calculation_ms,
            recovery_after_first_failure_ms=(now - first_failure) * 1000 if ack is not None and first_failure is not None else None)
        node.log("delivery_result", message_id=str(request.message_id), success=result.success,
                 retries=result.retries, attempts=[a.model_dump(mode="json") for a in attempts],
                 ttl_remaining=remaining, elapsed_ms=result.elapsed_ms, route_calculation_ms=calculation_ms,
                 route_policy=method + "_robust", policy=policy.as_json(), failures=failures, pre_retry_waits=waits,
                 memory_after=memory.snapshot(), ack_duplicate=ack.duplicate if ack is not None else None)
        return result

    route_p = list(policy.primary_route)
    if request.source != node.node_id or request.source != route_p[0] or request.destination != route_p[-1]:
        return finish(failure=error("invalid_route", "Robust policy endpoints differ from the request"))
    if method == "exit_link" and node.heartbeat is None:
        return finish(failure=error("resilience_disabled", "EXIT-LINK needs the Heartbeat (--resilient)"))
    if method != "exit_link" and node.heartbeat is not None:
        return finish(failure=error("information_leak", "Non-EXIT methods must run without the Heartbeat"))

    for index in range(request.max_retries + 1):
        if index:
            pause = max(0.0, min(policy.pause_s, deadline - policy.attempt_reserve_s - time.monotonic()))
            await asyncio.sleep(pause)
            waits.append(dict(kind="equal_pause", waited_ms=pause * 1000, limit_ms=policy.pause_s * 1000))
            if time.monotonic() + policy.attempt_reserve_s > deadline:
                return finish(failure=error("deadline_exceeded", f"No time left for another attempt within {policy.deadline_s}s"))
        memory_before = memory.snapshot()
        route_started = time.perf_counter()
        if method == "fixed_retry":
            route, reason = route_fixed(policy)
        elif method == "backup_route":
            route, reason = route_backup(policy, memory)
        elif method == "reactive_reroute":
            route, reason = route_reactive(policy, node.topology, memory, request.source, request.destination)
        else:
            route, reason = route_exit(policy, node.topology, node.heartbeat.database, excluded, index == 0)
        route_ms = (time.perf_counter() - route_started) * 1000
        calculation_ms += route_ms
        if route is None:
            node.log("robust_attempt", message_id=str(request.message_id), attempt=index + 1, route=None,
                     route_reason=reason, memory_before=memory_before, method=method)
            return finish(failure=error("no_route", "No route left for this method's information"))
        hops = len(route) - 1
        if hops > remaining:
            return finish(failure=error("ttl_expired", "Total forwarding budget cannot cover another route"))
        node.log("robust_attempt", message_id=str(request.message_id), attempt=index + 1, route=route,
                 ttl_sent=remaining, route_reason=reason, route_calculation_ms=route_ms,
                 memory_before=memory_before, excluded_links=[sorted(e) for e in sorted(excluded, key=sorted)],
                 method=method)
        message = Message(message_id=request.message_id, source=request.source, destination=request.destination,
                          timestamp=request.timestamp, payload=request.payload, route=route, ttl=remaining)
        remaining -= hops
        attempt_started, attempt_timestamp = time.monotonic(), utc_now()
        try:
            response = await asyncio.wait_for(node.process(message), max(0.0, deadline - attempt_started))
        except TimeoutError:
            attempts.append(Attempt(number=index + 1, route=route, started_at=attempt_timestamp,
                                    duration_ms=(time.monotonic() - attempt_started) * 1000,
                                    route_calculation_ms=route_ms, outcome="deadline_cut"))
            failures.append(dict(attempt=index + 1, code="deadline_cut", reported_by=node.node_id, inference=dict(kind="none")))
            return finish(failure=error("deadline_exceeded", f"Attempt cut off at the {policy.deadline_s}s deadline"))
        attempts.append(Attempt(number=index + 1, route=route, started_at=attempt_timestamp,
                                duration_ms=(time.monotonic() - attempt_started) * 1000, route_calculation_ms=route_ms,
                                outcome="ack" if isinstance(response, Ack) else response.code))
        if isinstance(response, Ack):
            if method == "backup_route":
                memory.clear_route(route)
            node.log("robust_attempt_result", message_id=str(request.message_id), attempt=index + 1, outcome="ack")
            return finish(ack=response)
        if first_failure is None:
            first_failure = time.monotonic()
        located = response.code in LOCATED and response.node in route[:-1]
        inference = dict(kind="none")
        if method == "backup_route" and response.code in RETRIABLE:
            memory.mark_route_failed(route)
            inference = dict(kind="route", route=route)
        elif method == "reactive_reroute":
            inference = reactive_inference(response, route)
            if inference["kind"] == "node":
                memory.exclude_node(inference["node"])
            elif inference["kind"] == "link":
                memory.exclude_link(*inference["link"])
        elif method == "exit_link" and located:
            position = route.index(response.node)
            excluded.add(frozenset((route[position], route[position + 1])))
            inference = dict(kind="link", link=[route[position], route[position + 1]])
        failures.append(dict(attempt=index + 1, code=response.code, reported_by=response.node,
                             detail=response.detail, inference=inference))
        node.log("robust_attempt_result", message_id=str(request.message_id), attempt=index + 1,
                 outcome=response.code, reported_by=response.node, inference=inference)
        if response.code not in RETRIABLE:
            return finish(failure=response)
        if index == request.max_retries:
            return finish(failure=error("retry_exhausted", f"Attempt limit reached; last error: {response.code}"))
        if response.node not in route[:-1]:
            return finish(failure=response)
    raise AssertionError("Bounded delivery loop must return")
