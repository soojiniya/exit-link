"""Stage 1 of the 10-floor expansion: profile loader and generalized limits.

The default profile must keep loading the verified 3-floor data unchanged; the
generalized models must also accept a 10-floor / 20-node ladder.
"""
import hashlib
import json
from datetime import datetime, timezone
from importlib.resources import files

import networkx as nx
import pytest
from pydantic import ValidationError

from exit_link.communication.protocol import (MAX_FRAME_BYTES, REQUEST, RESPONSE, Heartbeat,
                                              HeartbeatReply, encode_frame)
from exit_link.fault_detection.models import Advertisement
from exit_link.topology import loader
from exit_link.topology.graphs import build_communication_graph, build_movement_graph
from exit_link.topology.loader import (DEFAULT_PROFILE, ProfileDataUnavailableError, UnknownProfileError,
                                       load_building, load_communication, profile_data_files,
                                       resolve_profile, validate_locations)
from exit_link.topology.models import (MAX_COMMUNICATION_NODES, MAX_FLOORS, Building,
                                       CommunicationTopology)

# SHA-256 of the packaged 3-floor files at main 2b7190d (LF line endings, as stored
# in Git). Stage 1 must not touch them. CRLF checkouts are normalized before hashing.
THREE_FLOOR_SHA256 = {
    "building.json": "08995eaf87da692be83d495d214d17515063fc82e231dba4f44791caedf4cb65",
    "communication.json": "fced7fab9c10741e0dbb8fd2f3b62e403c4d7d783f37faeeb20be3f51c72ce28",
    "disaster_scenario.json": "16f836f6742275f40b38c47ec1a9c3fd434abf50799d282360a43f2d3995e640",
}
METADATA = {"schema_version": "1.0", "data_origin": "simulation", "description": "synthetic test data"}


def ladder_building(floors=10):
    nodes, edges = [], []
    for f in range(1, floors + 1):
        for suffix, kind in (("W", "corridor"), ("E", "corridor"), ("SW", "stair"), ("SE", "stair")):
            nodes.append(dict(id=f"F{f}_{suffix}", floor=f, kind=kind, label=f"{f}F {suffix}"))
        edges += [dict(source=f"F{f}_W", target=f"F{f}_E", kind="corridor", distance_m=20),
                  dict(source=f"F{f}_W", target=f"F{f}_SW", kind="corridor", distance_m=5),
                  dict(source=f"F{f}_E", target=f"F{f}_SE", kind="corridor", distance_m=5)]
        if f < floors:
            edges += [dict(source=f"F{f}_{s}", target=f"F{f + 1}_{s}", kind="stairs", distance_m=8) for s in ("SW", "SE")]
    nodes += [dict(id="EXIT_W", floor=1, kind="exit", label="W exit"), dict(id="EXIT_E", floor=1, kind="exit", label="E exit")]
    edges += [dict(source="F1_W", target="EXIT_W", kind="exit_access", distance_m=4),
              dict(source="F1_E", target="EXIT_E", kind="exit_access", distance_m=4)]
    return dict(metadata=METADATA, building_id="SYNTHETIC_BUILDING_10F", floors=list(range(1, floors + 1)),
                nodes=nodes, edges=edges)


def ladder_topology(floors=10):
    # N(2f-1) = F{f}_W, N(2f) = F{f}_E; N1..N6 keep their 3-floor locations.
    nodes = [dict(id=f"N{2 * f - 1 + i}", location_id=f"F{f}_{side}", host="127.0.0.1", port=9100 + 2 * f - 1 + i)
             for f in range(1, floors + 1) for i, side in enumerate(("W", "E"))]
    edges = []
    for f in range(1, floors + 1):
        edges.append(dict(source=f"N{2 * f - 1}", target=f"N{2 * f}"))
        if f < floors:
            edges += [dict(source=f"N{2 * f - 1}", target=f"N{2 * f + 1}"),
                      dict(source=f"N{2 * f}", target=f"N{2 * f + 2}")]
    return dict(metadata=METADATA, topology_id="SYNTHETIC_NETWORK_10F", directed=False, nodes=nodes, edges=edges)


def advertisements(count):
    now = datetime.now(timezone.utc)
    return [Advertisement(origin=f"N{i}", epoch=1, sequence=1, generated_at=now, links={f"N{i + 1}": "up"})
            for i in range(1, count + 1)]


# --- default profile compatibility ------------------------------------------------

def test_packaged_three_floor_data_is_unchanged():
    root = files("exit_link").joinpath("data", "simulation")
    digest = lambda name: hashlib.sha256(root.joinpath(name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert {name: digest(name) for name in THREE_FLOOR_SHA256} == THREE_FLOOR_SHA256


def test_default_profile_is_three_floors_and_matches_explicit_3f():
    assert DEFAULT_PROFILE == "3f" and resolve_profile() == "3f" and resolve_profile(None) == "3f"
    assert profile_data_files() == {"building": "building.json", "communication": "communication.json"}
    building, topology = load_building(), load_communication()
    assert building == load_building(profile="3f") and topology == load_communication(profile="3f")
    assert building.floors == [1, 2, 3] and len(building.nodes) == 14 and len(building.edges) == 15
    assert len(topology.nodes) == 6 and len(topology.edges) == 7
    assert [(n.id, n.location_id, n.port) for n in topology.nodes] == [
        ("N1", "F1_W", 9101), ("N2", "F1_E", 9102), ("N3", "F2_W", 9103),
        ("N4", "F2_E", 9104), ("N5", "F3_W", 9105), ("N6", "F3_E", 9106)]
    validate_locations(building, topology)


def test_explicit_path_still_works_and_cannot_be_combined_with_profile(tmp_path):
    custom = tmp_path / "building.json"
    custom.write_text(json.dumps(load_building().model_dump()), encoding="utf-8")
    assert load_building(custom) == load_building()
    with pytest.raises(ValueError, match="either an explicit path or a profile"):
        load_building(custom, profile="3f")


@pytest.mark.parametrize("profile", ["3F", "10F", "10", "", " 3f", "5f", 3])
def test_unknown_profile_is_rejected_with_clear_error(profile):
    with pytest.raises(UnknownProfileError, match="Unknown building profile.*expected one of: 10f, 3f"):
        load_building(profile=profile)
    with pytest.raises(UnknownProfileError):
        load_communication(profile=profile)
    assert issubclass(UnknownProfileError, ValueError)


def test_10f_profile_reads_its_own_files(tmp_path, monkeypatch):
    (tmp_path / "building_10f.json").write_text(json.dumps(ladder_building()), encoding="utf-8")
    (tmp_path / "communication_10f.json").write_text(json.dumps(ladder_topology()), encoding="utf-8")
    monkeypatch.setattr(loader, "_data_root", lambda: tmp_path)
    building, topology = load_building(profile="10f"), load_communication(profile="10f")
    assert building.building_id == "SYNTHETIC_BUILDING_10F" and building.floors == list(range(1, 11))
    assert topology.topology_id == "SYNTHETIC_NETWORK_10F" and len(topology.nodes) == 20
    validate_locations(building, topology)


def test_missing_profile_data_is_reported_clearly(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "_data_root", lambda: tmp_path)
    with pytest.raises(ProfileDataUnavailableError, match="'10f' has no building data file \\(building_10f.json\\)"):
        load_building(profile="10f")
    with pytest.raises(ProfileDataUnavailableError, match="'10f' has no communication data file"):
        load_communication(profile="10f")


# --- generalized building model ---------------------------------------------------

def test_ten_floor_building_is_valid_and_every_place_reaches_an_exit():
    building = Building.model_validate(ladder_building())
    graph = build_movement_graph(building)
    assert building.floors == list(range(1, 11)) and len(building.nodes) == 42 and len(building.edges) == 50
    assert all(nx.has_path(graph, place.id, "EXIT_W") for place in building.nodes)


@pytest.mark.parametrize("floors", [1, 2, 3, 5, MAX_FLOORS])
def test_consecutive_floor_counts_within_limit_are_valid(floors):
    assert Building.model_validate(ladder_building(floors)).floors == list(range(1, floors + 1))


@pytest.mark.parametrize("case", ["gap", "not_from_one", "duplicate", "too_many", "place_on_undeclared_floor", "empty"])
def test_invalid_floor_declarations_are_rejected(case):
    data = ladder_building()
    if case == "gap":
        data["floors"] = [1, 2, 3, 4, 6, 7, 8, 9, 10, 11]
    elif case == "not_from_one":
        data["floors"] = list(range(2, 12))
    elif case == "duplicate":
        data["floors"] = [1, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    elif case == "too_many":
        data = ladder_building(MAX_FLOORS)
        data["floors"] = list(range(1, MAX_FLOORS + 2))
    elif case == "place_on_undeclared_floor":
        data["floors"] = list(range(1, 10))
    else:
        data["floors"] = []
    with pytest.raises(ValidationError):
        Building.model_validate(data)


def test_place_floor_above_limit_is_rejected():
    data = ladder_building()
    data["nodes"][0]["floor"] = MAX_FLOORS + 1
    with pytest.raises(ValidationError):
        Building.model_validate(data)


def test_three_floor_data_with_two_declared_floors_is_still_rejected():
    data = load_building().model_dump()
    data["floors"] = [1, 2]
    with pytest.raises(ValidationError):
        Building.model_validate(data)


# --- generalized communication model ----------------------------------------------

def test_twenty_node_ladder_is_valid_and_contains_the_three_floor_network():
    topology = CommunicationTopology.model_validate(ladder_topology())
    graph = build_communication_graph(topology)
    assert len(topology.nodes) == 20 and graph.number_of_edges() == 28 and nx.node_connectivity(graph) == 2
    three = build_communication_graph(load_communication())
    assert set(three.edges) <= {tuple(e) for e in graph.edges} | {tuple(reversed(e)) for e in graph.edges}
    validate_locations(Building.model_validate(ladder_building()), topology)


@pytest.mark.parametrize("count,valid", [(1, False), (2, True), (6, True), (20, True),
                                         (MAX_COMMUNICATION_NODES, True), (MAX_COMMUNICATION_NODES + 1, False)])
def test_communication_node_count_limits(count, valid):
    nodes = [dict(id=f"N{i}", location_id=f"L{i}", host="127.0.0.1", port=20000 + i) for i in range(1, count + 1)]
    edges = [dict(source=f"N{i}", target=f"N{i + 1}") for i in range(1, count)] or [dict(source="N1", target="N1x")]
    data = dict(metadata=METADATA, topology_id="T", directed=False, nodes=nodes, edges=edges)
    if valid:
        assert len(CommunicationTopology.model_validate(data).nodes) == count
    else:
        with pytest.raises(ValidationError):
            CommunicationTopology.model_validate(data)


# --- heartbeat advertisement capacity ---------------------------------------------

@pytest.mark.parametrize("count", [6, 20, MAX_COMMUNICATION_NODES])
def test_heartbeat_and_reply_carry_every_node_advertisement_over_the_wire(count):
    ads = advertisements(count)
    request = Heartbeat(source="N1", destination="N2", advertisements=ads)
    reply = HeartbeatReply(source="N2", destination="N1", probe_id=request.probe_id, advertisements=ads)
    for frame, adapter in ((encode_frame(request), REQUEST), (encode_frame(reply), RESPONSE)):
        assert len(frame) - 4 <= MAX_FRAME_BYTES
        decoded = adapter.validate_python(json.loads(frame[4:]))
        assert decoded.advertisements == ads


def test_heartbeat_rejects_more_advertisements_than_the_node_limit():
    ads = advertisements(MAX_COMMUNICATION_NODES + 1)
    with pytest.raises(ValidationError):
        Heartbeat(source="N1", destination="N2", advertisements=ads)
    with pytest.raises(ValidationError):
        HeartbeatReply(source="N2", destination="N1", probe_id=Heartbeat(source="N1", destination="N2").probe_id,
                       advertisements=ads)
