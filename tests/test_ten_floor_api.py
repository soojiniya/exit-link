"""10f live API profile: one API process serves one building profile; 3f stays the default.

The optional real-TCP check starts the 20 owned 10f nodes through the API and kills N10
(set EXIT_LINK_10F_REAL_TCP=1). Nothing here reads or writes 10f study data.
"""
import os

import pytest
from fastapi.testclient import TestClient

from exit_link.api.security import ApiSettings
from exit_link.main import create_app

TOKEN = "ten-floor-api-test-token-" + "x" * 32
HEADERS = {"X-Exit-Link-Token": TOKEN}


def client_for(tmp_path, **options):
    app = create_app(ApiSettings(control_token=TOKEN, monitor_enabled=False, artifact_directory=tmp_path, **options))
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))


def test_profile_default_and_validation(monkeypatch):
    assert ApiSettings().profile == "3f"
    with pytest.raises(ValueError):
        ApiSettings(profile="5f")
    monkeypatch.delenv("EXIT_LINK_STAGE5_ARTIFACT_DIR", raising=False)
    monkeypatch.delenv("EXIT_LINK_PROFILE", raising=False)
    assert str(ApiSettings.from_env().artifact_directory).replace("\\", "/") == "data/measured/stage5"
    monkeypatch.setenv("EXIT_LINK_PROFILE", "10f")
    settings = ApiSettings.from_env()
    assert settings.profile == "10f"
    assert str(settings.artifact_directory).replace("\\", "/") == "data/measured/live-api-10f"


def test_3f_api_is_unchanged_by_default(tmp_path):
    with client_for(tmp_path) as client:
        building = client.get("/api/v1/building").json()
        assert building["building"]["building_id"] == "SYNTHETIC_BUILDING_01"
        assert len(building["floors"]) == 3 and len(building["building"]["nodes"]) == 14
        assert len(client.get("/api/v1/network").json()["topology"]["nodes"]) == 6


def test_10f_api_serves_10f_building_and_network(tmp_path):
    with client_for(tmp_path, profile="10f") as client:
        building = client.get("/api/v1/building").json()
        assert building["building"]["building_id"] == "SYNTHETIC_BUILDING_10F"
        assert [f["floor"] for f in building["floors"]] == list(range(1, 11))
        nodes = building["building"]["nodes"]
        assert len(nodes) == 42
        assert sorted(n["id"] for n in nodes if n["kind"] == "exit") == ["EXIT_E", "EXIT_W"]
        assert client.get("/api/v1/building/floors/10").json()["floor"] == 10
        network = client.get("/api/v1/network").json()
        assert network["topology"]["topology_id"] == "SYNTHETIC_NETWORK_10F"
        assert len(network["topology"]["nodes"]) == 20 and len(network["topology"]["edges"]) == 28


def test_10f_evacuation_scenario_west_stair_and_both_exits(tmp_path):
    """The 10f disaster_scenario_10f.json steps planned by the backend (no frontend routing)."""
    with client_for(tmp_path, profile="10f") as client:
        starts = ["F9_W", "F6_W", "F4_W"]
        normal = client.post("/api/v1/scenarios", json={"starts": starts}, headers=HEADERS)
        assert normal.status_code == 201, normal.text
        snapshot = normal.json()
        sid = snapshot["state"]["scenario_id"]
        before = {p["start_location"]: p for p in snapshot["plans"]}
        assert all(p["status"] == "route_found" for p in before.values())
        assert "F6_SW" in before["F9_W"]["path"]  # the normal route from 9F west uses the west stair through 6F
        stair = client.put(f"/api/v1/scenarios/{sid}/hazards", headers=HEADERS, json={
            "expected_revision": 1, "hazards": {"blocked_nodes": ["F6_SW"]}}).json()
        after = {p["start_location"]: p for p in stair["plans"]}
        assert all(p["status"] == "route_found" and "F6_SW" not in p["path"] for p in after.values())
        assert after["F9_W"]["path"] != before["F9_W"]["path"]
        exits = client.put(f"/api/v1/scenarios/{sid}/hazards", headers=HEADERS, json={
            "expected_revision": 2, "hazards": {"blocked_nodes": ["F6_SW", "EXIT_W", "EXIT_E"]}}).json()
        assert all(p["status"] == "no_route" and p["path"] == [] for p in exits["plans"])


@pytest.mark.skipif(os.environ.get("EXIT_LINK_10F_REAL_TCP") != "1", reason="set EXIT_LINK_10F_REAL_TCP=1 to start 20 real node processes")
def test_10f_api_real_tcp_reroute_after_n10(tmp_path):
    with client_for(tmp_path, profile="10f", experiments_enabled=True) as client:
        started = client.post("/api/v1/experiment", headers=HEADERS)
        assert started.status_code == 200, started.text
        try:
            assert sum(n["running"] for n in started.json()["nodes"]) == 20
            sid = client.post("/api/v1/scenarios", json={"starts": ["F9_W"]}, headers=HEADERS).json()["state"]["scenario_id"]
            body = {"expected_revision": 1, "start_location": "F9_W", "source_node": "N1", "destination_node": "N20",
                    "ttl": 48, "max_retries": 3, "timeout_seconds": 10}
            first = client.post(f"/api/v1/scenarios/{sid}/guidance", headers=HEADERS, json=body).json()
            assert first["ack_received"] and "N10" in first["transport_result"]["attempts"][-1]["route"]
            assert client.post("/api/v1/experiment/nodes/N10/fail", headers=HEADERS).status_code == 200
            body["expected_revision"] = client.get(f"/api/v1/scenarios/{sid}").json()["state"]["revision"]
            second = client.post(f"/api/v1/scenarios/{sid}/guidance", headers=HEADERS, json=body).json()
            assert second["ack_received"] and "N10" not in second["transport_result"]["attempts"][-1]["route"]
        finally:
            assert client.delete("/api/v1/experiment", headers=HEADERS).status_code == 200
