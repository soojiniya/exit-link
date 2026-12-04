"""Analysis of the robust study.

* ``mechanism_report``: the pilot report. Implementation checks only (timing, cleanup, memory
  reset, attempt mapping, cost fields, C4/C3 realisation). It deliberately reports NO success
  rate per method: pilot outcomes are never used to predict or pool with the main study.
* ``clopper_pearson`` / ``block_bootstrap_difference`` / ``prediction_agreement``: the
  pre-registered main-study summaries (the main analysis script is frozen with the
  pre-registration before the main run).
"""
import json
import math
import random
from pathlib import Path

from exit_link_robust.runner import completed_cells


def _binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p**i * (1 - p)**(n - i) for i in range(k + 1))


def clopper_pearson(k, n, alpha=0.05):
    """Exact two-sided interval by bisection on the binomial CDF."""
    if n == 0:
        return None
    def solve(target, k_cdf):  # p with P(X <= k_cdf; n, p) == target (decreasing in p)
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if _binom_cdf(k_cdf, n, mid) > target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2
    lower = 0.0 if k == 0 else solve(1 - alpha / 2, k - 1)
    upper = 1.0 if k == n else solve(alpha / 2, k)
    return [lower, upper]


def block_bootstrap_difference(differences, iterations=10000, seed=20261211):
    """Percentile 95% interval of the mean paired-block difference; ``degenerate`` when every
    block difference is equal (no variation, NOT precision)."""
    if not differences:
        return None
    rng = random.Random(seed)
    n = len(differences)
    means = sorted(sum(rng.choice(differences) for _ in range(n)) / n for _ in range(iterations))
    return dict(mean=sum(differences) / n, ci95=[means[int(0.025 * iterations)], means[int(0.975 * iterations) - 1]],
                degenerate=len(set(differences)) == 1, blocks=n)


def prediction_agreement(observed, predicted):
    """observed/predicted: {key: successes}. Agreement count plus every disagreement (never dropped)."""
    keys = sorted(set(observed) | set(predicted))
    mismatches = [dict(key=k, observed=observed.get(k), predicted=predicted.get(k)) for k in keys
                  if observed.get(k) != predicted.get(k)]
    return dict(compared=len(keys), agree=len(keys) - len(mismatches), mismatches=mismatches)


def mechanism_report(directory):
    plan, cells = completed_cells(directory)
    rows, problems, realization = [], [], []
    for index in sorted(cells):
        folder, cell = cells[index]
        msgs = sorted(cell["messages"], key=lambda m: m["position"])
        mapping_ok = all((m["arrived_by_attempt"] is not None) == (m.get("first_arrival_ms") is not None) and
                         (m["ack_attempt"] is None or m["arrived_by_attempt"] == m["ack_attempt"]) for m in msgs)
        cost = cell.get("cost") or {}
        row = dict(cell=folder.name, condition=cell["condition"], method=cell["method"], status=cell["status"],
                   comparable=cell["comparable"], timing_valid=cell.get("timing_valid"),
                   startup_ms=round(cell.get("startup_ms") or 0),
                   memory_initial_empty=(cell.get("memory_initial") or {}).get("source_empty"),
                   cleanup_ok=cell["cleanup"].get("all_owned_processes_exited") and cell["cleanup"].get("all_ports_free"),
                   attempt_mapping_consistent=mapping_ok,
                   attempts=[m["attempt_count"] for m in msgs], failed_attempts=[m["failed_attempts"] for m in msgs],
                   routes=[[a["route_reason"] for a in m["attempts"]] for m in msgs],
                   inferences=[[(a.get("inference") or {}).get("kind") for a in m["attempts"] if a.get("outcome") != "ack"]
                               for m in msgs],
                   cost_fields_present=all(k in cost for k in ("heartbeat_probes", "control_bytes", "data_bytes")),
                   heartbeat_probes=cost.get("heartbeat_probes"), control_bytes=cost.get("control_bytes"),
                   data_bytes=cost.get("data_bytes"), connects=(cell.get("connects") or {}).get("total"),
                   false_down=len((cell.get("heartbeat") or {}).get("false_down", [])),
                   faults=[(f["node"], f["schedule_basis"], round(f["lateness_ms"], 2) if f.get("lateness_ms") is not None else None)
                           for f in cell["faults"]],
                   restarts=[dict(node=r["node"], lateness_ms=round(r["lateness_ms"], 2),
                                  first_ok_connect_ms=r.get("first_ok_connect_after_restart_ms")) for r in cell["restarts"]],
                   c4=cell.get("c4"), inflight=cell.get("inflight"), error=cell.get("error"),
                   observe_error=cell.get("observe_error"))
        for key in ("comparable", "timing_valid", "memory_initial_empty", "cleanup_ok", "attempt_mapping_consistent",
                    "cost_fields_present"):
            if not row[key]:
                problems.append(dict(cell=folder.name, check=key))
        if cell.get("c4") is not None:
            c4 = cell["c4"]
            if c4["held"] and not c4["kill_during_hold"]:
                realization.append(dict(cell=folder.name, method=cell["method"], note="c4_kill_outside_hold",
                                        held_attempt=c4["held_attempt"], attempt1_on_primary=c4["message1_attempt1_on_primary"]))
            if c4["message1_attempt1_on_primary"] is False:
                realization.append(dict(cell=folder.name, method=cell["method"], note="c4_attempt1_not_on_primary"))
        rows.append(row)
    return dict(stage=plan["stage"], run_id=plan["run_id"], cells=len(rows), planned=plan["cells_planned"],
                note="mechanism checks only; no per-method success rates are computed for the pilot",
                problems=problems, realization_notes=realization, rows=rows)


# ---------------------------------------------------------------- pre-registered main-study analysis
METHOD_ORDER = ("fixed_retry", "backup_route", "reactive_reroute", "exit_link")
# Messages (of 3) expected to arrive within 6 s per cell, from the static topology and the fixed
# schedules (pre-registered). None = not predicted (an empirical outcome). Agreement with these is
# reported; it is never presented as evidence that one method is better.
_EAST, _WEST = (0, 3, 3, 3), (3, 3, 3, 3)
PREDICTED_SUCCESSES = {
    "C0-normal": _WEST,
    **{f"C1-single-{n}": (_EAST if n in ("N4", "N10", "N16") else _WEST) for n in ("N3", "N4", "N9", "N10", "N15", "N16")},
    "C2-info-lead-N10": _EAST, "C3-inflight-N10": _EAST,
    "C4-second-N12": (0, 3, 3, 3), "C4-second-N13": (0, 0, 3, 3),
    **{f"C5-restart-D{d}": (None, 3, 3, 3) for d in (0.5, 1.0, 2.0)},
    "C6-no-route": (0, 0, 0, 0), "C7-double-N10-N13": (0, 0, 3, 3),
}
CENSOR_MS = 6000.0


def _quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))] if values else None


def _fmt(value):
    return ">6000" if value == math.inf else value


def _censored_time(m):
    """Delivery time; a message that did not arrive within 6 s counts as > 6000 ms (never dropped)."""
    return m["first_arrival_ms"] if m.get("primary_endpoint") == "success" else math.inf


def main_report(directory, iterations=10000):
    plan, cells = completed_cells(directory)
    if plan["stage"] != "main":
        raise ValueError("main_report analyses the main study only (pilot plans are never analysed for results)")
    rows, by_block = [], {}
    for index in sorted(cells):
        folder, cell = cells[index]
        rows.append((folder.name, cell))
        by_block.setdefault((cell["condition"], cell["block"]), {})[cell["method"]] = cell
    report = dict(run_id=plan["run_id"], git_commit=plan.get("git_commit"), cells_planned=plan["cells_planned"],
                  cells_completed=len(rows), schedule_sha256=plan["schedule_sha256"],
                  preregistration_sha256=plan["preregistration_sha256"],
                  noncomparable_cells=[dict(cell=f, condition=c["condition"], method=c["method"], status=c["status"],
                                            error=c.get("error"), observe_error=c.get("observe_error"))
                                       for f, c in rows if not c["comparable"]],
                  aborted=plan.get("aborted", []), plan_status=plan["status"], conditions={})
    for name in plan["conditions"]:
        out = dict(methods={}, paired={}, c4=None, c5=None)
        for i, method in enumerate(METHOD_ORDER):
            mine = [c for _, c in rows if c["condition"] == name and c["method"] == method]
            comparable = [c for c in mine if c["comparable"]]
            positions = {}
            for p in range(3):
                msgs = [next(m for m in c["messages"] if m["position"] == p) for c in comparable]
                k = sum(m["primary_endpoint"] == "success" for m in msgs)
                unknown = sum(m["primary_endpoint"] == "unknown" for m in msgs)
                times = [_censored_time(m) for m in msgs]
                positions[str(p)] = dict(
                    messages=len(msgs), successes=k, unknown=unknown, rate_ci95=clopper_pearson(k, len(msgs) - unknown),
                    ack_within_6s=sum(bool(m.get("ack_within_deadline")) for m in msgs),
                    delivery_ms_p50=_fmt(_quantile(times, .5)), delivery_ms_p90=_fmt(_quantile(times, .9)),
                    first_attempt_success=sum(bool(m.get("first_attempt_success")) for m in msgs),
                    failed_attempts_mean=(sum(m.get("failed_attempts", 0) for m in msgs) / len(msgs)) if msgs else None)
            cost_keys = ("heartbeat_probes", "control_bytes", "data_bytes", "failed_attempts", "attempts")
            costs = {k: _quantile([c["cost"][k] for c in comparable], .5) for k in cost_keys} if comparable else {}
            costs["tcp_connects_p50"] = _quantile([c["connects"]["total"] for c in comparable], .5) if comparable else None
            costs["false_down_total"] = sum(len(c["heartbeat"]["false_down"]) for c in comparable)
            predicted = PREDICTED_SUCCESSES.get(name, (None,) * 4)[i]
            observed = [sum(m["primary_endpoint"] == "success" for m in c["messages"]) for c in comparable]
            out["methods"][method] = dict(
                cells=len(mine), comparable=len(comparable), positions=positions, cost_p50=costs,
                predicted_successes_per_cell=predicted,
                prediction=None if predicted is None else dict(
                    cells_agreeing=sum(o == predicted for o in observed), cells=len(observed),
                    disagreeing=[dict(block=c["block"], observed=o) for c, o in zip(comparable, observed) if o != predicted]))
        # paired blocks: a block is used only when all four cells are comparable (excluded blocks listed)
        blocks = {b: m for (c, b), m in by_block.items() if c == name}
        usable = {b: m for b, m in blocks.items() if len(m) == 4 and all(x["comparable"] for x in m.values())}
        out["blocks"] = dict(total=len(blocks), used_for_pairing=len(usable),
                             excluded=sorted(b for b in blocks if b not in usable))
        for other in ("fixed_retry", "backup_route", "reactive_reroute"):
            def m1(cell):
                return next(m for m in cell["messages"] if m["position"] == 0)
            succ = [sum(x["primary_endpoint"] == "success" for x in m["exit_link"]["messages"]) -
                    sum(x["primary_endpoint"] == "success" for x in m[other]["messages"]) for m in usable.values()]
            fails = [m1(m["exit_link"])["failed_attempts"] - m1(m[other])["failed_attempts"] for m in usable.values()]
            both = [(m1(m["exit_link"])["first_arrival_ms"] - m1(m[other])["first_arrival_ms"]) for m in usable.values()
                    if m1(m["exit_link"])["primary_endpoint"] == "success" and m1(m[other])["primary_endpoint"] == "success"]
            out["paired"][f"exit_link_minus_{other}"] = dict(
                successes_per_cell=block_bootstrap_difference(succ, iterations),
                message1_failed_attempts=block_bootstrap_difference(fails, iterations),
                message1_delivery_ms_both_succeeded=dict(pairs=len(both), **(block_bootstrap_difference(both, iterations) or {})))
        c4 = [(c["method"], c["c4"], c) for _, c in rows if c["condition"] == name and c.get("c4")]
        if c4:
            out["c4"] = {method: dict(
                cells=sum(1 for mm, _, _ in c4 if mm == method),
                held=sum(1 for mm, x, _ in c4 if mm == method and x["held"]),
                kill_during_hold=sum(1 for mm, x, _ in c4 if mm == method and x["kill_during_hold"]),
                kill_before_arrival=sum(1 for mm, x, _ in c4 if mm == method and x["kill_before_arrival"]),
                attempt1_not_on_primary=sum(1 for mm, x, _ in c4 if mm == method and x["message1_attempt1_on_primary"] is False),
                message1_success_when_realised=sum(1 for mm, x, c in c4 if mm == method and x["kill_during_hold"]
                                                   and next(m for m in c["messages"] if m["position"] == 0)["primary_endpoint"] == "success"),
                message1_success_when_not_realised=sum(1 for mm, x, c in c4 if mm == method and not x["kill_during_hold"]
                                                       and next(m for m in c["messages"] if m["position"] == 0)["primary_endpoint"] == "success"),
                unrealised_cells=[c["block"] for mm, x, c in c4 if mm == method and not x["kill_during_hold"]])
                for method in METHOD_ORDER}
        restarts = [(c["method"], r) for _, c in rows if c["condition"] == name for r in c.get("restarts", [])]
        if restarts:
            out["c5"] = {method: dict(
                restart_command_lateness_ms_max=max((r["lateness_ms"] for mm, r in restarts if mm == method), default=None),
                node_started_after_t0_ms=sorted(round(r["node_started_after_t0_ms"]) for mm, r in restarts if mm == method and r.get("node_started_after_t0_ms") is not None),
                first_ok_connect_after_t0_ms=sorted(round(r["first_ok_connect_after_restart_ms"]) for mm, r in restarts if mm == method and r.get("first_ok_connect_after_restart_ms") is not None))
                for method in METHOD_ORDER}
        report["conditions"][name] = out
    report["scope"] = ("20-node ladder, one source/destination pair, Windows loopback TCP, process-kill faults, the "
                       "pre-registered timers. No hypothesis test in this plan; outcomes fixed by the topology are "
                       "reported as agreement with the pre-registered predictions, never as superiority.")
    return report
