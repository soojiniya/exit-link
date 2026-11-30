"""Stage 3: LocalCluster accepts the 10f profile and separate settings while the
3f defaults stay byte-for-byte the command the verified experiments used."""
import asyncio
import os

import pytest

from exit_link.simulation.processes import ClusterSettings, LocalCluster

# The literal node arguments LocalCluster used before ClusterSettings existed.
VERIFIED_3F_ARGUMENTS = ["--timeout", "1.5", "--resilient", "--heartbeat-interval", "0.1",
                         "--heartbeat-timeout", "0.15", "--failure-threshold", "2",
                         "--recovery-threshold", "2", "--state-ttl", "3"]


def test_default_settings_reproduce_the_verified_3f_command():
    assert ClusterSettings().arguments() == VERIFIED_3F_ARGUMENTS


def test_default_cluster_is_still_the_six_node_3f_network(tmp_path):
    cluster = LocalCluster(tmp_path)
    assert [node.id for node in cluster.topology.nodes] == [f"N{i}" for i in range(1, 7)]
    assert cluster.settings == ClusterSettings() and cluster.relay_delay == 0.35
    assert cluster.evidence_events is True


def test_10f_cluster_has_20_nodes_and_28_links_on_reserved_ports(tmp_path):
    cluster = LocalCluster(tmp_path, profile="10f", settings=ClusterSettings(state_ttl=6))
    assert [node.id for node in cluster.topology.nodes] == [f"N{i}" for i in range(1, 21)]
    assert len(cluster.topology.edges) == 28
    assert len({node.port for node in cluster.topology.nodes}) == 20
    assert cluster.settings.arguments()[-2:] == ["--state-ttl", "6"]


@pytest.mark.parametrize("kwargs", [dict(timeout=0), dict(state_ttl=0.4), dict(failure_threshold=0)])
def test_invalid_settings_are_rejected_before_any_process_starts(kwargs):
    with pytest.raises(ValueError):
        ClusterSettings(**kwargs)


def test_unknown_profile_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        LocalCluster(tmp_path, profile="5f")


@pytest.mark.skipif(os.environ.get("EXIT_LINK_10F_REAL_TCP") != "1",
                    reason="set EXIT_LINK_10F_REAL_TCP=1 to start 20 real node processes")
def test_20_real_tcp_nodes_converge_and_clean_up(tmp_path):
    async def run():
        cluster = LocalCluster(tmp_path, relay_delay=0, profile="10f")
        cluster.evidence_events = False
        try:
            cluster.start_all()
            await cluster.wait_ready(timeout=60)
            assert len(cluster.alive_nodes()) == 20
        finally:
            await cluster.close()
        assert cluster.alive_nodes() == []
    asyncio.run(run())
