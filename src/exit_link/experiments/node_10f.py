"""10f experiment launcher: the same instrumented TCPNode as the 3f study, with the
10f retry policy bound before ``communication.node`` is imported.

Usage (built by ``experiments.ten_floor.TenFloorSettings``)::

    python -m exit_link.experiments.node_10f node --id N1 ... --policy-10f '{"method": "exit_link", ...}'

``--policy-10f`` is consumed here and removed before the node's own argument parser
runs. ``fixed_retry`` additionally drops ``--resilient`` (no Heartbeat), exactly as
``experiments/fixed_retry_node.py`` does for 3f. Persistent Heartbeat probes are
counted with the same ``benchmark_probe_attempt`` event the 3f launcher emits for
one-shot probes. No source file is modified; normal servers never import this.
"""
import json
import os
import sys
import time

FLAG = "--policy-10f"


def take_policy(argv):
    if FLAG not in argv:
        raise SystemExit(f"{FLAG} is required")
    index = argv.index(FLAG)
    raw = argv[index + 1]
    del argv[index:index + 2]
    return json.loads(raw)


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
    return retry_10f.POLICY


def main():
    policy = install(take_policy(sys.argv))
    from exit_link.experiments.node import main as instrumented_main
    return instrumented_main(fixed=policy.method == "fixed_retry")


if __name__ == "__main__":
    raise SystemExit(main())
