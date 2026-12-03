"""Node launcher of the robust study (``python -m exit_link_robust.node node --id N1 ...``).

Consumed here and removed before the node's own parser runs:
* ``--policy-robust <json>``: RobustPolicy fields, bound before ``communication.node`` is imported.
* ``--hold-robust <json>`` (optional): ``{"node": "N11", "message_id": "...", "seconds": 0.3}``.
  Only that node holds, only that message, only its first relay through the node
  (``relay_wait`` before the hold, ``relay_release`` after it). Applied identically to every
  method: whether a method's route passes the node is part of what is measured.

Instrumentation (no production process imports this): Heartbeat probes on persistent channels
(``benchmark_probe_attempt``), timed TCP connects (``benchmark_connect``), data-path frame bytes
(``benchmark_data_frame``); Heartbeat frame bytes come from ``experiments.node``
(``benchmark_control_frame``). Non-EXIT methods run without ``--resilient`` (no Heartbeat).
"""
import asyncio
import importlib.abc
import importlib.util
import json
import os
import sys
import time

POLICY_FLAG, HOLD_FLAG = "--policy-robust", "--hold-robust"


def take(argv, flag, required=True):
    if flag not in argv:
        if required:
            raise SystemExit(f"{flag} is required")
        return None
    index = argv.index(flag)
    raw = argv[index + 1]
    del argv[index:index + 2]
    return json.loads(raw)


def emit(node_id, event, **fields):
    print(json.dumps(dict(event=event, node=node_id, pid=os.getpid(), benchmark_perf_ns=time.perf_counter_ns(),
                          **fields)), flush=True)


def patch_hold(node_class, hold):
    original = node_class.deliver_or_forward
    state = dict(consumed=False)

    async def held(self, message):
        if (not state["consumed"] and self.node_id == hold["node"] and str(message.message_id) == hold["message_id"]
                and message.hop_index > 0 and message.destination != self.node_id and message.ttl):
            state["consumed"] = True
            next_node = message.route[message.hop_index + 1]
            self.log("relay_wait", message, configured_delay_s=hold["seconds"], hold_mode="robust_first_relay",
                     next_node=next_node, hop_index=message.hop_index)
            await asyncio.sleep(hold["seconds"])
            self.log("relay_release", message, next_node=next_node, hop_index=message.hop_index)
        return await original(self, message)

    node_class.deliver_or_forward = held


def install_after_import(hook):
    """Run ``hook(TCPNode)`` right after ``exit_link.communication.node`` is imported."""
    if "exit_link.communication.node" in sys.modules:
        raise RuntimeError("communication.node already imported; the hold would bind too late")

    class AfterImport(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name != "exit_link.communication.node":
                return None
            sys.meta_path.remove(self)
            spec = importlib.util.find_spec(name)
            execute = spec.loader.exec_module

            def exec_module(module):
                execute(module)
                hook(module.TCPNode)
            spec.loader.exec_module = exec_module
            return spec
    sys.meta_path.insert(0, AfterImport())


def install(policy_fields, node_id):
    if "exit_link.communication.node" in sys.modules:
        raise RuntimeError("communication.node already imported; the robust policy would not bind")
    from exit_link.communication import protocol, reliable
    from exit_link_robust import policy as robust
    robust.POLICY = robust.RobustPolicy.from_json(policy_fields)
    robust.MEMORY = robust.SourceMemory(robust.POLICY.memory_ttl_s)
    reliable.deliver_reliably = robust.deliver_robust
    emit(node_id, "robust_memory_initial", method=robust.POLICY.method, empty=robust.MEMORY.empty(),
         memory=robust.MEMORY.snapshot())

    original_channel = protocol.PersistentChannel.exchange

    async def counted(self, request, timeout):
        if isinstance(request, protocol.Heartbeat):
            emit(node_id, "benchmark_probe_attempt", destination=request.destination, transport="persistent")
        return await original_channel(self, request, timeout)
    protocol.PersistentChannel.exchange = counted

    original_write = protocol.write_frame
    data_types = (protocol.Message, protocol.Ack, protocol.ErrorResponse)

    async def data_write(writer, value, timeout):
        await original_write(writer, value, timeout)
        if isinstance(value, data_types):
            emit(node_id, "benchmark_data_frame", frame_type=value.type, bytes=len(protocol.encode_frame(value)),
                 message_id=str(value.message_id) if value.message_id is not None else None)
    protocol.write_frame = data_write

    original_connect = asyncio.open_connection

    async def timed(host, port, *args, **kwargs):
        started, error = time.perf_counter_ns(), None
        try:
            return await original_connect(host, port, *args, **kwargs)
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            emit(node_id, "benchmark_connect", port=port, ok=error is None, error=error,
                 connect_ms=(time.perf_counter_ns() - started) / 1e6)
    asyncio.open_connection = timed
    return robust.POLICY


def main():
    node_id = sys.argv[sys.argv.index("--id") + 1]
    hold = take(sys.argv, HOLD_FLAG, required=False)
    policy = install(take(sys.argv, POLICY_FLAG), node_id)
    emit(node_id, "robust_launcher", module_file=__file__, method=policy.method, hold=hold)
    if hold:
        install_after_import(lambda node_class: patch_hold(node_class, hold))
    from exit_link.experiments.node import main as instrumented_main
    return instrumented_main(fixed=policy.method != "exit_link")


if __name__ == "__main__":
    raise SystemExit(main())
