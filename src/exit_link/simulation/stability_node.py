"""Stability-test launcher: the normal resilient TCP node plus Heartbeat RTT logging.

Used only by scripts/stability_10f.py. It wraps the ``exchange`` name that
``fault_detection.heartbeat`` calls for each one-shot probe and
``PersistentChannel.exchange`` used by persistent probes, times the call and prints one
``heartbeat_rtt`` JSON line next to the node's own log. Routing, retry, Heartbeat
state and all other behavior are the unmodified ``exit_link.communication`` node.
"""
import json
import sys
import time


def install(node_id):
    from exit_link.communication import protocol
    from exit_link.fault_detection import heartbeat

    original = heartbeat.exchange
    original_channel = protocol.PersistentChannel.exchange

    async def timed_exchange(host, port, request, timeout):
        return await timed(lambda: original(host, port, request, timeout), request)

    async def timed_channel_exchange(self, request, timeout):
        return await timed(lambda: original_channel(self, request, timeout), request)

    async def timed(call, request):
        started = time.perf_counter_ns()
        ok, failure = False, None
        try:
            response = await call()
            ok = True
            return response
        except BaseException as exc:
            # Recorded only; the exception is re-raised unchanged to the Heartbeat service.
            failure = {"type": type(exc).__name__, "reason": getattr(exc, "reason", None),
                       "errno": getattr(exc, "cause_errno", getattr(exc, "errno", None)),
                       "winerror": getattr(exc, "cause_winerror", getattr(exc, "winerror", None))}
            raise
        finally:
            record = {"event": "heartbeat_rtt", "node": node_id, "peer": getattr(request, "destination", None),
                      "ok": ok, "rtt_ms": (time.perf_counter_ns() - started) / 1e6,
                      "monotonic_ns": time.monotonic_ns()}
            if failure:
                record["failure"] = failure
            print(json.dumps(record), flush=True)

    heartbeat.exchange = timed_exchange  # one-shot probes (default)
    protocol.PersistentChannel.exchange = timed_channel_exchange  # persistent probes (opt-in)


def main():
    node_id = sys.argv[sys.argv.index("--id") + 1]
    install(node_id)
    from exit_link.communication.__main__ import main as node_main
    return node_main()


if __name__ == "__main__":
    raise SystemExit(main())
