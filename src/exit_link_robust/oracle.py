"""Static topology predictions (no processes, no timing). Used to pre-register which outcomes
are fixed by the graph alone, so that measured results are reported as agreement with these
predictions and never as evidence of superiority.

Assumptions of every prediction: all faults exist before message 1 is sent; message 1 is sent
before the Heartbeat can know them (EXIT-LINK's first attempt uses P); up to 4 attempts; the
deadline never binds (the 4th attempt starts ~2.5 s after the send, the last allowed start is 4.5 s).
"""
import itertools
import time

import networkx as nx

from exit_link.topology.loader import load_communication
from exit_link_robust.policy import RobustPolicy, SourceMemory, route_backup, route_reactive, static_graph

PRIMARY = ("N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20")
BACKUP = ("N1", "N3", "N5", "N7", "N9", "N11", "N13", "N15", "N17", "N19", "N20")
METHODS = ("fixed_retry", "backup_route", "reactive_reroute", "reactive_link_only", "exit_link")


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _first_dead(route, dead):
    for i, n in enumerate(route):
        if n in dead:
            return route[i - 1], n
    return None


def predict_message1(method, dead, topology=None, max_attempts=4):
    """(success, attempts used, routes) for message 1 with ``dead`` nodes known to nobody at send time."""
    topology = topology or load_communication(profile="10f")
    graph = static_graph(topology)
    policy = RobustPolicy(method="backup_route", primary_route=PRIMARY, backup_route=BACKUP)
    clock = _Clock()
    memory = SourceMemory(6.0, clock)
    link_excluded = set()
    routes = []
    for attempt in range(1, max_attempts + 1):
        clock.t += 0.8
        if method == "fixed_retry":
            route = list(PRIMARY)
        elif method == "backup_route":
            route, _ = route_backup(policy, memory)
        elif method == "reactive_reroute":
            route, _ = route_reactive(policy, topology, memory, "N1", "N20")
        elif method == "reactive_link_only":
            g = graph.copy()
            g.remove_edges_from(tuple(l) for l in link_excluded)
            primary_ok = not {frozenset(l) for l in zip(PRIMARY, PRIMARY[1:])} & link_excluded
            try:
                route = list(PRIMARY) if primary_ok else nx.shortest_path(g, "N1", "N20")
            except nx.NetworkXNoPath:
                route = None
        elif method == "exit_link":
            if attempt == 1:
                route = list(PRIMARY)
            else:
                g = graph.copy()
                g.remove_nodes_from(dead)
                try:
                    route = nx.shortest_path(g, "N1", "N20")
                except (nx.NetworkXNoPath, nx.NodeNotFound):
                    route = None
        else:
            raise ValueError(method)
        if route is None:
            return False, attempt - 1, routes
        routes.append(route)
        failed = _first_dead(route, dead)
        if failed is None:
            return True, attempt, routes
        reporter, next_hop = failed
        if method == "backup_route":
            memory.mark_route_failed(route)
        elif method == "reactive_reroute":
            memory.exclude_node(next_hop)          # connect-phase failure names the next hop
        elif method == "reactive_link_only":
            link_excluded.add(frozenset((reporter, next_hop)))
    return False, max_attempts, routes


def failure_tables(topology=None):
    topology = topology or load_communication(profile="10f")
    graph = static_graph(topology)
    inner = [n for n in sorted(graph, key=lambda x: int(x[1:])) if n not in ("N1", "N20")]

    def klass(dead):
        if not nx.has_path(graph.subgraph(set(graph) - dead), "N1", "N20"):
            return "cut"
        if dead <= set(PRIMARY):
            return "primary_only"
        if dead <= set(BACKUP):
            return "backup_only"
        return "both_risers"
    tables = {}
    for k in (1, 2):
        table = {}
        for combo in itertools.combinations(inner, k):
            dead = set(combo)
            row = table.setdefault(klass(dead), dict(count=0, **{m: 0 for m in METHODS},
                                                     reactive_attempts={}, examples=[]))
            row["count"] += 1
            if len(row["examples"]) < 3:
                row["examples"].append(sorted(dead, key=lambda x: int(x[1:])))
            for m in METHODS:
                ok, used, _ = predict_message1(m, dead, topology)
                row[m] += ok
                if m == "reactive_reroute" and ok:
                    row["reactive_attempts"][str(used)] = row["reactive_attempts"].get(str(used), 0) + 1
        tables["single" if k == 1 else "double"] = table
    tables["double_totals"] = {m: sum(r[m] for r in tables["double"].values()) for m in METHODS}
    tables["assumptions"] = __doc__.split("\n\n")[1].replace("\n", " ")
    tables["generated_at_unix"] = int(time.time())
    return tables
