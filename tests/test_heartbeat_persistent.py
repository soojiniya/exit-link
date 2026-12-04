"""Stage 3.5: opt-in persistent Heartbeat streams.

The default one-shot path (one TCP connection per probe, server closes first) is the
verified 3f behavior and must stay unchanged; persistent mode is only enabled by the
10f stability settings. Real loopback sockets, in-process nodes.
"""
import asyncio
import socket

import pytest

from exit_link.communication.node import TCPNode
from exit_link.communication.protocol import (
    ConnectionFailed, ErrorResponse, Heartbeat, HeartbeatReply, PersistentChannel, StatusRequest,
    encode_frame, exchange, read_frame,
)
from exit_link.fault_detection.state import HeartbeatConfig
from exit_link.simulation.processes import ClusterSettings
from exit_link.topology.loader import load_communication

CONFIG = HeartbeatConfig(interval=0.05, timeout=0.15, failure_threshold=2, recovery_threshold=2, state_ttl=3)


def free_topology():
    """The 3f topology with every node on a currently free loopback port."""
    data = load_communication().model_dump()
    sockets = []
    try:
        for node in data["nodes"]:
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            sockets.append(sock)
            node["port"] = sock.getsockname()[1]
    finally:
        for sock in sockets:
            sock.close()
    return type(load_communication()).model_validate(data)


def node(topology, node_id, persistent, tmp_path):
    return TCPNode(node_id, topology, timeout=1.5, heartbeat_config=CONFIG, heartbeat_persistent=persistent,
                   guidance_state=tmp_path / f"{node_id}.json")


async def raw_heartbeat(port, writer=None, reader=None):
    if writer is None:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(encode_frame(Heartbeat(source="N1", destination="N2")))
    await writer.drain()
    return reader, writer, await read_frame(reader, 2)


# --- default (3f) behavior is unchanged ------------------------------------------------------

def test_default_settings_and_nodes_do_not_enable_persistent_streams(tmp_path):
    assert ClusterSettings().heartbeat_persistent is False
    assert "--heartbeat-persistent" not in ClusterSettings().arguments()
    assert ClusterSettings(heartbeat_persistent=True).arguments()[-1] == "--heartbeat-persistent"
    default = TCPNode("N2", free_topology(), heartbeat_config=CONFIG, guidance_state=tmp_path / "g.json")
    assert default.heartbeat_persistent is False and default.heartbeat.persistent is False
    assert default.heartbeat.channels == {}
    # Without Heartbeat there is nothing to keep open, even if the flag is passed.
    assert TCPNode("N2", free_topology(), heartbeat_persistent=True,
                   guidance_state=tmp_path / "h.json").heartbeat_persistent is False


def test_default_node_still_closes_after_one_heartbeat_reply(tmp_path):
    async def run():
        topology = free_topology()
        server = node(topology, "N2", False, tmp_path)
        server.heartbeat.start = lambda: None  # serve only; no outgoing probes
        await server.start()
        try:
            port = server.config.port
            reader, writer, reply = await raw_heartbeat(port)
            assert reply["type"] == "heartbeat_reply"
            assert await asyncio.wait_for(reader.read(1), 2) == b""  # server closed first, as before
            writer.close()
        finally:
            await server.close()
    asyncio.run(run())


def test_default_heartbeat_service_uses_one_shot_exchange(tmp_path, monkeypatch):
    from exit_link.fault_detection import heartbeat as module
    calls = []

    async def fake_exchange(host, port, request, timeout):
        calls.append((port, request.destination, timeout))
        raise ConnectionFailed(host, port, ConnectionRefusedError(111, "refused"))

    monkeypatch.setattr(module, "exchange", fake_exchange)
    service = node(free_topology(), "N1", False, tmp_path).heartbeat
    asyncio.run(service.probe("N2"))
    assert calls and calls[0][1] == "N2" and calls[0][2] == CONFIG.timeout
    assert service.states["N2"].failures == 1


# --- persistent mode ---------------------------------------------------------------------------

def test_persistent_node_answers_many_heartbeats_on_one_stream_and_rejects_other_requests(tmp_path):
    async def run():
        topology = free_topology()
        server = node(topology, "N2", True, tmp_path)
        server.heartbeat.start = lambda: None
        await server.start()
        try:
            port = server.config.port
            reader, writer, first = await raw_heartbeat(port)
            for _ in range(5):
                _, _, reply = await raw_heartbeat(port, writer, reader)
                assert reply["type"] == "heartbeat_reply"
            writer.write(encode_frame(StatusRequest()))
            await writer.drain()
            assert (await read_frame(reader, 2))["code"] == "invalid_message"
            assert await asyncio.wait_for(reader.read(1), 2) == b""  # stream ends after a non-heartbeat
            writer.close()
            # Ordinary requests on new connections are unaffected.
            status = await exchange("127.0.0.1", port, StatusRequest(), 2)
            assert status.node == "N2"
        finally:
            await server.close()
    asyncio.run(run())


def test_channel_reuses_one_connection_and_reconnects_only_after_failure(tmp_path):
    async def run():
        topology = free_topology()
        server = node(topology, "N2", True, tmp_path)
        server.heartbeat.start = lambda: None
        await server.start()
        channel = PersistentChannel("127.0.0.1", server.config.port)
        try:
            for _ in range(20):
                reply = await channel.exchange(Heartbeat(source="N1", destination="N2"), 1)
                assert isinstance(reply, HeartbeatReply)
            assert channel.opened == 1
            await server.close()
            with pytest.raises(Exception):
                await channel.exchange(Heartbeat(source="N1", destination="N2"), 0.5)
            assert channel.writer is None  # failed stream is dropped, never reused
            with pytest.raises(ConnectionFailed):
                await channel.exchange(Heartbeat(source="N1", destination="N2"), 0.5)
            restarted = node(topology, "N2", True, tmp_path)
            restarted.heartbeat.start = lambda: None
            await restarted.start()
            try:
                assert isinstance(await channel.exchange(Heartbeat(source="N1", destination="N2"), 1), HeartbeatReply)
                assert channel.opened == 2
            finally:
                await restarted.close()
        finally:
            await channel.close()
            if server.server is not None:
                await server.close()
    asyncio.run(run())


def test_channel_timeout_closes_the_stream_so_a_late_reply_is_never_read():
    async def run():
        replies = []

        async def slow(reader, writer):
            frame = await read_frame(reader, 2)
            await asyncio.sleep(0.3)
            reply = HeartbeatReply(source=frame["destination"], destination=frame["source"], probe_id=frame["probe_id"])
            writer.write(encode_frame(reply))
            replies.append(reply.probe_id)
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(slow, "127.0.0.1", 0)
        channel = PersistentChannel("127.0.0.1", server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(TimeoutError):
                await channel.exchange(Heartbeat(source="N1", destination="N2"), 0.1)
            assert channel.writer is None and channel.opened == 1
        finally:
            await channel.close()
            server.close()
            await server.wait_closed()
    asyncio.run(run())


def test_persistent_heartbeat_detects_failure_and_recovery_without_reconnecting_when_healthy(tmp_path):
    """N1-N2 over real persistent streams: steady state uses one stream per direction,
    a stopped peer is still declared down, and a restarted peer recovers."""
    async def wait_for(predicate, timeout=5):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if predicate():
                return True
            await asyncio.sleep(0.02)
        return False

    async def run():
        topology = free_topology()
        n1, n2 = node(topology, "N1", True, tmp_path), node(topology, "N2", True, tmp_path)
        await n1.start()
        await n2.start()
        try:
            assert await wait_for(lambda: n1.heartbeat.states["N2"].status == "up")
            await asyncio.sleep(0.5)  # ~10 probe rounds
            assert n1.heartbeat.channels["N2"].opened == 1 and n2.heartbeat.channels["N1"].opened == 1
            await n2.close()
            assert await wait_for(lambda: n1.heartbeat.states["N2"].status == "down")
            n2 = node(topology, "N2", True, tmp_path)
            await n2.start()
            assert await wait_for(lambda: n1.heartbeat.states["N2"].status == "up")
            assert n1.heartbeat.channels["N2"].opened == 2
        finally:
            await n1.close()
            await n2.close()
    asyncio.run(run())
