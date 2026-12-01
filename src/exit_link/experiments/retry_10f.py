"""10f-only source retry policies (experiment launchers only; production nodes never import this).

Fixed + Retry and EXIT-LINK share ONE bounded loop, so every budget is identical:

* attempts = ``request.max_retries + 1``, retries only at the source node;
* TTL: a full route's hop count is reserved before every attempt (as ``reliable.py``);
* overall deadline ``deadline_s`` (from the request's arrival at the source): no attempt
  starts unless ``attempt_reserve_s`` remains, and a running attempt is cut off at the
  deadline (outcome ``deadline_cut``), so nothing that happens after the deadline can
  count as a success and the source always answers before the client gives up;
* the same retriable error codes as ``reliable.py``.

Pre-retry waiting has two pre-registered modes:

* ``baseline``: Fixed + Retry retries immediately (as in the 3f study); EXIT-LINK waits
  at most ``settle_s`` for its Heartbeat state to change on the failed route (an
  information-gathering step of the algorithm, recorded per retry).
* ``equal_pause``: both methods pause exactly ``equal_pause_s`` before every retry
  (EXIT-LINK then recomputes from whatever state it has; no early exit).

Only the route policy differs:

* ``fixed_retry``: always ``initial_route``; no Heartbeat.
* ``exit_link`` (conservative): a link is excluded only when its failure is located
  exactly, i.e. a route node reports ``connection_failed`` or ``invalid_response``
  about its own next hop. A ``timeout`` never names a link: every hop waits with the
  same limit, so the reporter is normally the source itself and the failure may be
  anywhere downstream. Before every retry the source waits at most ``settle_s`` for
  its Heartbeat link state to show a change on the failed route, then recomputes the
  route from fresh state (baseline mode). No node is ever excluded wholesale.

The 3f modules (``reliable.py``, ``fixed_retry.py``) are not changed or imported.
"""
import asyncio
import time
from dataclasses import asdict, dataclass

from exit_link.communication.protocol import Ack, Attempt, DeliveryResult, ErrorResponse, Message, utc_now
from exit_link.routing.communication import available_graph, choose_route

METHODS = ("fixed_retry", "exit_link")
WAIT_MODES = ("baseline", "equal_pause")
RETRIABLE = frozenset({"connection_failed", "timeout", "invalid_response"})  # == reliable.py (tested)
LOCATED = frozenset({"connection_failed", "invalid_response"})  # reporter -> its next hop


@dataclass(frozen=True)
class Policy10f:
    method: str
    deadline_s: float = 6.0          # same as the 3f client response deadline
    attempt_reserve_s: float = 1.5   # one node hop timeout: never start an attempt that cannot finish
    wait_mode: str = "baseline"
    settle_s: float = 0.5            # baseline, exit_link: max wait for fresh Heartbeat state
    settle_poll_s: float = 0.05
    equal_pause_s: float = 0.5       # equal_pause: identical pause for both methods

    def __post_init__(self):
        if self.method not in METHODS:
            raise ValueError(f"Unknown 10f method: {self.method}")
        if self.wait_mode not in WAIT_MODES:
            raise ValueError(f"Unknown retry wait mode: {self.wait_mode}")
        if not 0 < self.attempt_reserve_s < self.deadline_s:
            raise ValueError("attempt_reserve_s must be positive and below deadline_s")
        if self.settle_s < 0 or self.equal_pause_s < 0 or self.settle_poll_s <= 0:
            raise ValueError("Waits must be non-negative and the poll interval positive")


POLICY: Policy10f | None = None  # bound by experiments/node_10f.py in the child process


def _links(route):
    return list(zip(route, route[1:]))


async def deliver_10f(node, request, policy: Policy10f | None = None):
    policy = policy or POLICY
    if policy is None:
        raise RuntimeError("10f retry policy is not bound")
    exit_link = policy.method == "exit_link"
    started = time.monotonic()
    deadline = started + policy.deadline_s
    attempts, excluded, waits, failures = [], set(), [], []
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
            recovery_after_first_failure_ms=(now - first_failure) * 1000 if ack is not None and first_failure is not None else None,
        )
        node.log("delivery_result", message_id=str(request.message_id), success=result.success,
                 retries=result.retries, attempts=[a.model_dump(mode="json") for a in attempts],
                 ttl_remaining=remaining, elapsed_ms=result.elapsed_ms, route_calculation_ms=calculation_ms,
                 recovery_after_first_failure_ms=result.recovery_after_first_failure_ms,
                 route_policy=policy.method + "_10f", policy=asdict(policy), failures=failures, pre_retry_waits=waits,
                 ack_duplicate=ack.duplicate if ack is not None else None)
        return result

    if request.source != node.node_id or request.destination not in node.nodes:
        return finish(failure=error("invalid_route", "Unknown destination or wrong source node"))
    if exit_link and node.heartbeat is None:
        return finish(failure=error("resilience_disabled", "Start the source with --resilient"))
    initial = request.initial_route
    if not exit_link and (initial is None or initial[0] != request.source or initial[-1] != request.destination):
        return finish(failure=error("invalid_route", "Fixed retry needs initial_route from source to destination"))

    async def settle(failed_route):
        """Wait (bounded) until Heartbeat state alone no longer supports the failed route."""
        limit = max(0.0, min(policy.settle_s, deadline - policy.attempt_reserve_s - time.monotonic()))
        begin = time.monotonic()
        changed = False
        while True:
            graph = available_graph(node.topology, node.heartbeat.database, set())
            if not all(graph.has_edge(a, b) for a, b in _links(failed_route)):
                changed = True
                break
            if time.monotonic() - begin >= limit:
                break
            await asyncio.sleep(policy.settle_poll_s)
        return dict(kind="heartbeat_settle", waited_ms=(time.monotonic() - begin) * 1000, limit_ms=limit * 1000,
                    state_changed=changed)

    for index in range(request.max_retries + 1):
        if index:
            if policy.wait_mode == "equal_pause":
                pause = max(0.0, min(policy.equal_pause_s, deadline - policy.attempt_reserve_s - time.monotonic()))
                await asyncio.sleep(pause)
                waits.append(dict(kind="equal_pause", waited_ms=pause * 1000, limit_ms=policy.equal_pause_s * 1000))
            elif exit_link:
                waits.append(await settle(attempts[-1].route))
            if time.monotonic() + policy.attempt_reserve_s > deadline:
                return finish(failure=error("deadline_exceeded",
                                            f"No time left for another attempt within {policy.deadline_s}s"))
        route_started = time.perf_counter()
        route = None
        if not exit_link:
            route = initial
        else:
            database = node.heartbeat.database
            if index == 0 and initial is not None:
                graph = available_graph(node.topology, database, excluded)
                if all(graph.has_edge(a, b) for a, b in _links(initial)):
                    route = initial
            if route is None:
                route = choose_route(node.topology, database, request.source, request.destination, excluded)
        route_ms = (time.perf_counter() - route_started) * 1000
        calculation_ms += route_ms
        if route is None:
            return finish(failure=error("no_route", "No route in fresh bidirectional link state"))
        hops = len(route) - 1
        if hops > remaining:
            return finish(failure=error("ttl_expired", "Total forwarding budget cannot cover another route"))
        node.log("route_selected" if index == 0 else ("route_changed" if exit_link else "route_reused"),
                 message_id=str(request.message_id), route=route, attempt=index + 1, route_calculation_ms=route_ms,
                 excluded_links=[sorted(e) for e in sorted(excluded, key=sorted)], route_policy=policy.method + "_10f")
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
            if first_failure is None:
                first_failure = time.monotonic()
            failures.append(dict(attempt=index + 1, code="deadline_cut", reported_by=node.node_id,
                                 location="unknown_downstream", link=None,
                                 detail=f"Attempt still running at the {policy.deadline_s}s deadline"))
            return finish(failure=error("deadline_exceeded", f"Attempt cut off at the {policy.deadline_s}s deadline"))
        attempts.append(Attempt(number=index + 1, route=route, started_at=attempt_timestamp,
                                duration_ms=(time.monotonic() - attempt_started) * 1000, route_calculation_ms=route_ms,
                                outcome="ack" if isinstance(response, Ack) else response.code))
        if isinstance(response, Ack):
            return finish(ack=response)
        if first_failure is None:
            first_failure = time.monotonic()
        if response.code not in RETRIABLE:
            return finish(failure=response)
        if index == request.max_retries:
            return finish(failure=error("retry_exhausted", f"Attempt limit reached; last error: {response.code}"))
        if response.node not in route[:-1]:
            return finish(failure=response)
        position = route.index(response.node)
        link = [route[position], route[position + 1]]
        located = response.code in LOCATED
        failures.append(dict(attempt=index + 1, code=response.code, reported_by=response.node,
                             location="exact_link" if located else "unknown_downstream",
                             link=link if located else None, detail=response.detail))
        if exit_link and located:
            excluded.add(frozenset(link))
        node.log("retry_scheduled", message_id=str(request.message_id), attempt=index + 2, previous_error=response.code,
                 reported_by=response.node, failure_location="exact_link" if located else "unknown_downstream",
                 failed_link=link if located else None, excluded=bool(exit_link and located),
                 ttl_remaining=remaining, route_policy=policy.method + "_10f")
    raise AssertionError("Bounded delivery loop must return")
