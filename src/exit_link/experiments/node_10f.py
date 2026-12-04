"""10f experiment launcher: the same instrumented TCPNode as the 3f study, with the
10f retry policy bound before ``communication.node`` is imported.

Usage (built by ``experiments.ten_floor.TenFloorSettings``)::

    python -m exit_link.experiments.node_10f node --id N1 ... --policy-10f '{"method": "exit_link", ...}'

``--policy-10f`` (and the optional ``--hold-10f``) are consumed here and removed before
the node's own argument parser runs. ``fixed_retry`` additionally drops ``--resilient`` (no Heartbeat), exactly as
``experiments/fixed_retry_node.py`` does for 3f. Persistent Heartbeat probes are
counted with the same ``benchmark_probe_attempt`` event the 3f launcher emits for
one-shot probes. Every TCP connect is timed (``benchmark_connect``) so the forwarding
connect limit can be checked against real loopback connect times.

In-flight fault hold (only the node the runner starts with ``--relay-delay``):
``{"mode": "persistent"}`` keeps the node's normal relay delay for every relayed
message; ``{"mode": "first_transmission"}`` delays only the first message this node
relays (message 1, attempt 1 in an in-flight cell) and then relays without delay.
No source file is modified; normal servers never import this.
"""
import asyncio
import importlib.abc
import importlib.util
import json
import os
import sys
import time

FLAG = "--policy-10f"
HOLD_FLAG = "--hold-10f"
HOLD_MODES = ("persistent", "first_transmission")


def take(argv, flag, required=True):
    if flag not in argv:
        if required:
            raise SystemExit(f"{flag} is required")
        return None
    index = argv.index(flag)
    raw = argv[index + 1]
    del argv[index:index + 2]
    return json.loads(raw)


def take_policy(argv):
    return take(argv, FLAG)


def patch_first_transmission(node_class):
    """Delay only the first relayed message on a node that has a relay delay; later relays
    (other messages and every retry) pass without delay. The relay_wait event is the
    in-flight fault trigger, logged exactly as the persistent mode logs it."""
    original = node_class.deliver_or_forward

    async def first_only(self, message):
        if self.relay_delay and message.hop_index > 0 and message.destination != self.node_id and message.ttl:
            delay, self.relay_delay = self.relay_delay, 0  # consumed: later relays are not delayed
            self.log("relay_wait", message, configured_delay_s=delay, hold_mode="first_transmission")
            await asyncio.sleep(delay)
        return await original(self, message)

    node_class.deliver_or_forward = first_only


def install_hold(hold):
    """Bind the hold mode on TCPNode right after ``communication.node`` is first imported.

    The node module must not be imported here: ``experiments.node`` patches protocol
    functions before that import, exactly as in the 3f study. A one-shot meta-path hook
    patches the class as soon as the normal import finishes.
    """
    mode = (hold or {}).get("mode", "persistent")
    if mode not in HOLD_MODES:
        raise SystemExit(f"Unknown hold mode: {mode}")
    if mode == "persistent":
        return mode
    if "exit_link.communication.node" in sys.modules:
        raise RuntimeError("communication.node already imported; the hold mode would bind too late")

    class AfterImport(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name != "exit_link.communication.node":
                return None
            sys.meta_path.remove(self)
            spec = importlib.util.find_spec(name)
            execute = spec.loader.exec_module

            def exec_module(module):
                execute(module)
                patch_first_transmission(module.TCPNode)
            spec.loader.exec_module = exec_module
            return spec

    sys.meta_path.insert(0, AfterImport())
    return mode


def install_connect_timing(node_id):
    original = asyncio.open_connection

    async def timed(host, port, *args, **kwargs):
        started = time.perf_counter_ns()
        error = None
        try:
            return await original(host, port, *args, **kwargs)
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            print(json.dumps(dict(event="benchmark_connect", node=node_id, pid=os.getpid(), port=port,
                                  ok=error is None, error=error, connect_ms=(time.perf_counter_ns() - started) / 1e6,
                                  benchmark_perf_ns=time.perf_counter_ns())), flush=True)

    asyncio.open_connection = timed


def install(policy_fields):
    if "exit_link.communication.node" in sys.modules:
        raise RuntimeError("communication.node already imported; the 10f policy would not bind")
    from exit_link.communication import protocol, reliable
    from exit_link.experiments import retry_10f

    retry_10f.POLICY = retry_10f.Policy10f(**policy_fields)
    reliable.deliver_reliably = retry_10f.deliver_10f
    node_id = sys.argv[sys.argv.index("--id") + 1]
    original = protocol.PersistentChannel.exchange

    async def counted(self, request, timeout):
        if isinstance(request, protocol.Heartbeat):
            print(json.dumps(dict(event="benchmark_probe_attempt", node=node_id, pid=os.getpid(),
                                  benchmark_perf_ns=time.perf_counter_ns(), destination=request.destination,
                                  transport="persistent")), flush=True)
        return await original(self, request, timeout)

    protocol.PersistentChannel.exchange = counted
    install_connect_timing(node_id)
    return retry_10f.POLICY


def main():
    hold = take(sys.argv, HOLD_FLAG, required=False)
    policy = install(take_policy(sys.argv))
    install_hold(hold)
    from exit_link.experiments.node import main as instrumented_main
    return instrumented_main(fixed=policy.method == "fixed_retry")


if __name__ == "__main__":
    raise SystemExit(main())
