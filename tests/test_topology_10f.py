"""Stage 2 of the 10-floor expansion: packaged 10f building, network and scenario data.

Communication routes (TCP nodes N*) and evacuation routes (building places F*/EXIT_*)
are computed on separate graphs; these tests keep them apart.
"""
from datetime import datetime, timezone

import networkx as nx
import pytest

from exit_link.evacuation.models import HazardUpdate, Passage
from exit_link.evacuation.service import ScenarioSession
from exit_link.fault_detection.models import Advertisement
from exit_link.fault_detection.state import LinkStateDatabase
from exit_link.routing.communication import available_graph, choose_route
from exit_link.routing.evacuation import validate_hazards
from exit_link.topology.graphs import build_communication_graph, build_movement_graph
from exit_link.topology.loader import load_building, load_communication, load_scenario, validate_locations

FLOORS = list(range(1, 11))
WEST = {f: f"N{2 * f - 1}" for f in FLOORS}
EAST = {f: f"N{2 * f}" for f in FLOORS}
SOURCE, DESTINATION = "N1", "N20"


@pytest.fixture(scope="module")
def building():
    return load_building(profile="10f")


@pytest.fixture(scope="module")
def topology():
    return load_communication(profile="10f")


def link_state(topology, failed=(), local="N1"):
    """Fresh link state as seen by `local`: failed nodes publish nothing and their
    neighbours advertise the link to them as down (confirmed Heartbeat failure)."""
    now = datetime.now(timezone.utc)
    neighbours = {node.id: set() for node in topology.nodes}
    for edge in topology.edges:
        neighbours[edge.source].add(edge.target)
        neighbours[edge.target].add(edge.source)
    database = LinkStateDatabase(topology, local, 6)
    for node in topology.nodes:
        if node.id in failed:
            continue
        links = {other: "down" if other in failed else "up" for other in neighbours[node.id]}
        assert database.accept(Advertisement(origin=node.id, epoch=1, sequence=1, generated_at=now, links=links),
                               local=node.id == local)
    return database


# --- building -------------------------------------------------------------------------

def test_building_has_ten_floors_42_places_50_links_and_two_ground_exits(building):
    assert building.building_id == "SYNTHETIC_BUILDING_10F" and building.floors == FLOORS
    assert len(building.nodes) == 42 and len(building.edges) == 50
    for floor in FLOORS:
        on_floor = {node.id: node.kind for node in building.nodes if node.floor == floor and node.kind != "exit"}
        assert on_floor == {f"F{floor}_W": "corridor", f"F{floor}_E": "corridor",
                            f"F{floor}_SW": "stair", f"F{floor}_SE": "stair"}
    exits = {node.id: node.floor for node in building.nodes if node.kind == "exit"}
    assert exits == {"EXIT_W": 1, "EXIT_E": 1}
    kinds = [edge.kind for edge in building.edges]
    assert kinds.count("corridor") == 30 and kinds.count("stairs") == 18 and kinds.count("exit_access") == 2
    access = {frozenset((e.source, e.target)) for e in building.edges if e.kind == "exit_access"}
    assert access == {frozenset(("F1_W", "EXIT_W")), frozenset(("F1_E", "EXIT_E"))}


def test_stairs_connect_every_adjacent_floor_on_both_sides(building):
    stairs = {frozenset((e.source, e.target)) for e in building.edges if e.kind == "stairs"}
    assert stairs == {frozenset((f"F{f}_{s}", f"F{f + 1}_{s}")) for f in range(1, 10) for s in ("SW", "SE")}


def test_every_place_reaches_an_exit_under_normal_conditions(building):
    graph = build_movement_graph(building)
    assert nx.is_connected(graph)
    session = ScenarioSession(building)
    for place in building.nodes:
        plan = session.plan(place.id)
        assert plan.status == "route_found" and plan.exit_id in {"EXIT_W", "EXIT_E"}, place.id


def test_first_three_floors_keep_the_3f_places_links_and_distances(building):
    three = load_building()
    ten_places = {node.id: node for node in building.nodes}
    for node in three.nodes:
        assert ten_places[node.id] == node
    ten_edges = {frozenset((e.source, e.target)): (e.kind, e.distance_m) for e in building.edges}
    for edge in three.edges:
        assert ten_edges[frozenset((edge.source, edge.target))] == (edge.kind, edge.distance_m)
    # 3f is unchanged and still the default profile.
    assert three.building_id == "SYNTHETIC_BUILDING_01" and three.floors == [1, 2, 3]


# --- communication network ---------------------------------------------------------------

def test_network_has_20_nodes_two_per_floor_and_28_ladder_links(building, topology):
    validate_locations(building, topology)
    assert topology.topology_id == "SYNTHETIC_NETWORK_10F" and len(topology.nodes) == 20
    assert [(n.id, n.location_id) for n in topology.nodes] == \
        [(node, f"F{f}_{side}") for f in FLOORS for node, side in ((WEST[f], "W"), (EAST[f], "E"))]
    assert [n.port for n in topology.nodes] == list(range(9101, 9121))
    assert {n.host for n in topology.nodes} == {"127.0.0.1"}
    links = {frozenset((e.source, e.target)) for e in topology.edges}
    expected = ({frozenset((WEST[f], EAST[f])) for f in FLOORS}
                | {frozenset((WEST[f], WEST[f + 1])) for f in range(1, 10)}
                | {frozenset((EAST[f], EAST[f + 1])) for f in range(1, 10)})
    assert len(topology.edges) == 28 and links == expected


def test_3f_nodes_and_links_are_preserved_as_the_first_entries(topology):
    three = load_communication()
    assert topology.nodes[:6] == three.nodes
    # Same seven links in the same order keeps NetworkX tie-breaking stable for N1..N6.
    assert topology.edges[:7] == three.edges
    assert three.topology_id == "SYNTHETIC_NETWORK_01" and len(three.nodes) == 6


def test_communication_and_movement_graphs_stay_separate(building, topology):
    movement, communication = build_movement_graph(building), build_communication_graph(topology)
    assert set(movement).isdisjoint(communication)
    assert movement.graph["graph_type"] == "movement" and communication.graph["graph_type"] == "communication"
    assert all("distance_m" not in attrs for _, _, attrs in communication.edges(data=True))


def test_normal_route_follows_the_east_riser(topology):
    route = choose_route(topology, link_state(topology), SOURCE, DESTINATION)
    assert route == ["N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20"]
    assert len(route) - 1 == 10


@pytest.mark.parametrize("failed", [f"N{i}" for i in range(2, 20)])
def test_any_single_intermediate_failure_leaves_a_detour(topology, failed):
    route = choose_route(topology, link_state(topology, {failed}), SOURCE, DESTINATION)
    assert route is not None and failed not in route
    assert route[0] == SOURCE and route[-1] == DESTINATION


def test_mid_building_failure_reroutes_through_the_west_riser(topology):
    route = choose_route(topology, link_state(topology, {"N10"}), SOURCE, DESTINATION)
    assert route == ["N1", "N3", "N5", "N7", "N9", "N11", "N12", "N14", "N16", "N18", "N20"]


def test_excluding_only_the_failed_link_is_narrower_than_a_node_failure(topology):
    # reliable.deliver_reliably excludes the failing link before Heartbeat confirms the node;
    # the detour may still use N10 through its other links.
    route = choose_route(topology, link_state(topology), SOURCE, DESTINATION, {frozenset(("N8", "N10"))})
    assert route == ["N1", "N3", "N5", "N7", "N9", "N10", "N12", "N14", "N16", "N18", "N20"]


def test_sequential_failures_with_a_remaining_crossing_still_route(topology):
    # N10 then N12 (the node the first detour uses) leaves the 7th-floor crossing.
    route = choose_route(topology, link_state(topology, {"N10", "N12"}), SOURCE, DESTINATION)
    assert route == ["N1", "N3", "N5", "N7", "N9", "N11", "N13", "N14", "N16", "N18", "N20"]


@pytest.mark.parametrize("failed", [("N9", "N10"), ("N10", "N11"), ("N2", "N3"), ("N19", "N18")])
def test_cut_sets_partition_the_network_and_return_no_route(topology, failed):
    database = link_state(topology, set(failed))
    assert choose_route(topology, database, SOURCE, DESTINATION) is None
    graph = available_graph(topology, database)
    assert not (SOURCE in graph and DESTINATION in graph and nx.has_path(graph, SOURCE, DESTINATION))


def test_ladder_is_two_connected_so_one_failure_never_partitions_it(topology):
    graph = build_communication_graph(topology)
    assert nx.node_connectivity(graph) == 2 and nx.diameter(graph) == 10


# --- disaster scenario and evacuation ---------------------------------------------------------

def test_10f_scenario_is_separate_from_the_3f_scenario(building):
    scenario, three = load_scenario(profile="10f"), load_scenario()
    assert scenario.starts == ["F9_W", "F6_W", "F4_W"] and len(scenario.steps) == 2
    assert three.starts == ["F3_W", "F2_E"]
    for step in scenario.steps:
        validate_hazards(building, step)
    with pytest.raises(ValueError):
        validate_hazards(load_building(), scenario.steps[0])  # F6_SW does not exist in the 3f building


def test_normal_evacuation_uses_the_west_stairs(building):
    session = ScenarioSession(building)
    plans = {start: session.plan(start) for start in ("F9_W", "F6_W", "F4_W")}
    assert {s: (p.exit_id, p.distance_m) for s, p in plans.items()} == \
        {"F9_W": ("EXIT_W", 78), "F6_W": ("EXIT_W", 54), "F4_W": ("EXIT_W", 38)}
    assert plans["F9_W"].path == ["F9_W", "F9_SW", "F8_SW", "F7_SW", "F6_SW", "F5_SW", "F4_SW", "F3_SW",
                                  "F2_SW", "F1_SW", "F1_W", "EXIT_W"]


def test_blocked_6f_west_stair_moves_upper_floors_to_the_east_stairs(building):
    session = ScenarioSession(building)
    session.update(load_scenario(profile="10f").steps[0])
    upper, sixth, lower = session.plan("F9_W"), session.plan("F6_W"), session.plan("F4_W")
    assert (upper.exit_id, upper.distance_m) == ("EXIT_E", 98)
    assert upper.path == ["F9_W", "F9_E", "F9_SE", "F8_SE", "F7_SE", "F6_SE", "F5_SE", "F4_SE", "F3_SE",
                          "F2_SE", "F1_SE", "F1_E", "EXIT_E"]
    assert (sixth.exit_id, sixth.distance_m) == ("EXIT_E", 74)
    assert all("F6_SW" not in plan.path for plan in (upper, sixth, lower))
    assert (lower.exit_id, lower.distance_m) == ("EXIT_W", 38)  # below the blockage: unchanged


def test_both_exits_blocked_means_no_evacuation_route(building):
    session = ScenarioSession(building)
    session.update(load_scenario(profile="10f").steps[1])
    for start in ("F9_W", "F6_W", "F4_W"):
        plan = session.plan(start)
        assert plan.status == "no_route" and plan.reason == "no_available_exit" and plan.path == []
        assert {c.exit_id: c.status for c in plan.candidates} == {"EXIT_E": "blocked", "EXIT_W": "blocked"}


def test_blocked_stair_passage_is_avoided_like_a_blocked_place(building):
    session = ScenarioSession(building)
    session.update(HazardUpdate(blocked_passages=[Passage(source="F6_SW", target="F5_SW")]))
    plan = session.plan("F9_W")
    assert plan.exit_id == "EXIT_E" and plan.distance_m == 98
    assert not any({a, b} == {"F6_SW", "F5_SW"} for a, b in zip(plan.path, plan.path[1:]))


def test_hazards_do_not_change_the_communication_network(building, topology):
    session = ScenarioSession(building)
    session.update(load_scenario(profile="10f").steps[1])
    assert load_communication(profile="10f") == topology
    assert choose_route(topology, link_state(topology), SOURCE, DESTINATION)[-1] == DESTINATION
