"""Build the web data of the 10f robustness/fairness study (ten_floor_robust_v1, 352 cells) for Analytics.
Read-only on the study folder and on the independent audit folder; writes only --out.

    python scripts/build_ten_floor_robust_web.py \
        --main-dir data/measured/ten-floor-robust/main-20261203-1809 \
        --audit-dir <Documents>/EXIT-LINK-AUDIT/audit352-20261204 \
        --out frontend/src/data/study/ten-floor-robust-study.json

* analysis.json is embedded verbatim (no number recomputed or rounded); SHA-256 of every source file is recorded.
* One short row per cell is taken from trial.json (the runner's per-cell record, whose message endpoints the
  independent audit re-derived from the raw N20 logs with 0 mismatches). Early-detour cells additionally read the
  first `neighbor_suspect` of N10 from the raw node logs.
* `derived` holds summaries computed here from those rows (totals with Clopper-Pearson 95% intervals, E/R common
  blocks, C4 realisation under three definitions, early detours, false downs, cost, sensitivity, selection bias).
  `npm run verify:ten-floor-robust` recomputes every one of them from the rows; `--source` re-reads the originals.
The 400-cell study (data/measured/ten-floor/main-20261201) is a separate study and is not read.
"""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path

P = ["N1", "N2", "N4", "N6", "N8", "N10", "N12", "N14", "N16", "N18", "N20"]
B = ["N1", "N3", "N5", "N7", "N9", "N11", "N13", "N15", "N17", "N19", "N20"]
METHODS = ["fixed_retry", "backup_route", "reactive_reroute", "exit_link"]
DEADLINE_MS = 6000.0


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lf_sha256(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def rel(ns, t0):
    return None if ns is None else round((ns - t0) / 1e6, 1)


def route_kind(route):
    if route is None:
        return "none"
    return "P" if route == P else "B" if route == B else "other"


def nearest(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, max(0, math.ceil(q * len(v)) - 1))] if v else None


def binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson(k, n):
    def solve(target, kk):
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if binom_cdf(kk, n, mid) > target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2
    return [0.0 if k == 0 else solve(0.975, k - 1), 1.0 if k == n else solve(0.025, k)]


def first_suspect(cell_dir, t0, node="N10"):
    """Earliest neighbor_suspect about `node` (ms after t0) in the raw logs of its neighbours."""
    best = None
    for log in sorted((cell_dir / "p").glob("*.jsonl.gz")):
        with gzip.open(log, "rt", encoding="utf-8") as f:
            for line in f:
                if '"neighbor_suspect"' not in line:
                    continue
                e = json.loads(line)
                if e.get("event") == "neighbor_suspect" and e.get("neighbor") == node and e["benchmark_perf_ns"] >= t0:
                    t = (e["benchmark_perf_ns"] - t0) / 1e6
                    best = t if best is None else min(best, t)
    return None if best is None else round(best, 1)


def cell_row(index, entry, trial, plan_schedule):
    t0 = trial["t0_perf_ns"]
    sch = plan_schedule[index]
    msgs = []
    for m in sorted(trial["messages"], key=lambda m: m["position"]):
        msgs.append(dict(
            position=m["position"],
            success=m["primary_endpoint"] == "success",
            arrival_ms=m["first_arrival_ms"] if m["primary_endpoint"] == "success" else None,
            ack=bool(m.get("ack_within_deadline")),
            failed_attempts=m["failed_attempts"],
            attempts=[dict(n=a["attempt"], kind=route_kind(a["route"]), route=a["route"] if route_kind(a["route"]) == "other" else None, reason=a.get("route_reason"),
                           t_ms=rel(a["started_perf_ns"], t0), outcome=a.get("outcome")) for a in m["attempts"]],
            arrived_by_attempt=m.get("arrived_by_attempt"), ack_attempt=m.get("ack_attempt")))
    c4 = trial.get("c4")
    cost = trial["cost"]
    cleanup = trial["cleanup"]
    return dict(
        index=index, folder=entry["folder"], condition=sch["condition"], block=sch["block"], method=sch["method"],
        comparable=entry["comparable"], trial_sha256=entry["sha256"],
        cleanup=dict(error=cleanup.get("error"), normal_stop_confirmed=cleanup.get("normal_stop_confirmed"),
                     processes_exited=cleanup["all_owned_processes_exited"], ports_free=cleanup["all_ports_free"]),
        timing_valid=trial["timing_valid"],
        faults=[dict(node=f["node"], sched_ms=rel(f["scheduled_perf_ns"], t0), issued_ms=rel(f["issued_perf_ns"], t0),
                     confirmed_ms=rel(f["confirmed_perf_ns"], t0)) for f in trial["faults"]],
        restarts=[dict(node=r["node"], requested_ms=rel(r["requested_perf_ns"], t0), started_ms=round(r["node_started_after_t0_ms"], 1))
                  for r in trial["restarts"]],
        messages=msgs,
        cost=dict(probes=cost["heartbeat_probes"], control_bytes=cost["control_bytes"], control_frames=cost["control_frames"],
                  data_bytes=cost["data_bytes"], connects=trial["connects"]["total"], connects_ok=trial["connects"]["ok"]),
        neighbor_down_n10_first_ms=min((d["t_ms"] for d in trial["heartbeat"]["neighbor_down"] if d["target"] == "N10" and d["t_ms"] >= 0), default=None),
        false_down=len(trial["heartbeat"]["false_down"]),
        c4=None if not c4 else dict(
            second=c4["second_node"], held=c4["held"], held_next_node=c4["held_next_node"], kill_during_hold=c4["kill_during_hold"],
            attempt1_on_primary=c4["message1_attempt1_on_primary"], relay_wait_ms=c4["relay_wait_ms"], relay_release_ms=c4["relay_release_ms"],
            kill_issued_ms=c4["kill_issued_ms"], arrival_ms=c4["message1_arrival_ms"]))


def derive(cells, plan):
    comp = [c for c in cells if c["comparable"]]
    out = {}

    def totals(rows):
        res = {}
        for m in METHODS:
            ms = [x for c in rows if c["method"] == m for x in c["messages"]]
            k = sum(x["success"] for x in ms)
            res[m] = dict(cells=sum(1 for c in rows if c["method"] == m), successes=k, messages=len(ms), ci95=clopper_pearson(k, len(ms)),
                          acks=sum(x["ack"] for x in ms), attempts=sum(len(x["attempts"]) for x in ms), failed_attempts=sum(x["failed_attempts"] for x in ms))
        return res
    out["totals_comparable"] = totals(comp)
    out["totals_all"] = totals(cells)

    blocks = {}
    for c in cells:
        blocks.setdefault((c["condition"], c["block"]), {})[c["method"]] = c
    out["blocks"] = dict(total=len(blocks), complete=sum(1 for v in blocks.values() if len(v) == 4),
                         with_noncomparable=sorted([k[0], k[1]] for k, v in blocks.items() if not all(x["comparable"] for x in v.values())))
    # EXIT-LINK vs Reactive, message by message
    er = [k for k, v in blocks.items() if v["exit_link"]["comparable"] and v["reactive_reroute"]["comparable"]]
    dis = [dict(condition=k[0], block=k[1], position=p) for k in er for p in range(3)
           if blocks[k]["exit_link"]["messages"][p]["success"] != blocks[k]["reactive_reroute"]["messages"][p]["success"]]
    dis_all = [dict(condition=k[0], block=k[1], position=p) for k in blocks for p in range(3)
               if blocks[k]["exit_link"]["messages"][p]["success"] != blocks[k]["reactive_reroute"]["messages"][p]["success"]]
    out["er_common"] = dict(blocks=len(er), messages=3 * len(er), disagreements=dis,
                            successes={m: sum(blocks[k][m]["messages"][p]["success"] for k in er for p in range(3)) for m in ("exit_link", "reactive_reroute")},
                            by_position={m: [sum(blocks[k][m]["messages"][p]["success"] for k in er) for p in range(3)] for m in ("exit_link", "reactive_reroute")},
                            all_blocks=len(blocks), all_messages=3 * len(blocks), disagreements_all_blocks=dis_all)
    # C4 under three definitions
    c4 = {}
    notes = []
    for cond in [k for k in plan["conditions"] if plan["conditions"][k]["kind"] == "second"]:
        c4[cond] = {}
        for m in METHODS:
            cs = [c for c in cells if c["condition"] == cond and c["method"] == m]
            row = dict(cells=len(cs), noncomparable=sum(not c["comparable"] for c in cs), held=0, runner=0, prereg=0, exposed=0,
                       m1_success=0, m1_success_exposed=0, next_nodes=sorted({c["c4"]["held_next_node"] for c in cs if c["c4"]["held_next_node"]}))
            for c in cs:
                x = c["c4"]
                runner = bool(x["kill_during_hold"])
                prereg = runner and x["attempt1_on_primary"] is True
                exposed = prereg and x["held_next_node"] == x["second"]
                ok = c["messages"][0]["success"]
                row["held"] += bool(x["held"]); row["runner"] += runner; row["prereg"] += prereg; row["exposed"] += exposed
                row["m1_success"] += ok; row["m1_success_exposed"] += ok and exposed
                if x["held"] and (runner != prereg or (not runner)):
                    notes.append(dict(cell=c["folder"], condition=cond, method=m, block=c["block"], runner=runner, prereg=prereg,
                                      attempt1_on_primary=x["attempt1_on_primary"], attempt1_route=c["messages"][0]["attempts"][0]["route"],
                                      relay_wait_ms=x["relay_wait_ms"], relay_release_ms=x["relay_release_ms"], kill_issued_ms=x["kill_issued_ms"],
                                      held_next_node=x["held_next_node"], second=x["second"], arrival_ms=x["arrival_ms"], m1_success=c["messages"][0]["success"]))
            c4[cond][m] = row
    out["c4"] = dict(by_condition=c4, unrealised_notes=notes)
    # early detours: EXIT-LINK cells with an N10 kill at t0 whose message-1 attempt 1 (sent < 200 ms) left P
    early, eligible = [], 0
    for c in cells:
        if c["method"] != "exit_link" or not any(f["node"] == "N10" and f["sched_ms"] == 0 for f in c["faults"]):
            continue
        a1 = c["messages"][0]["attempts"][0] if c["messages"][0]["attempts"] else None
        if not a1 or a1["t_ms"] >= 200:
            continue
        eligible += 1
        if a1["kind"] != "P":
            early.append(dict(cell=c["folder"], condition=c["condition"], block=c["block"], comparable=c["comparable"], attempt1_ms=a1["t_ms"],
                              attempt1_route=a1["route"], attempt1_outcome=a1["outcome"], suspect_ms=c.get("_suspect_ms"),
                              neighbor_down_ms=c["neighbor_down_n10_first_ms"], first_attempt_success=a1["outcome"] == "ack",
                              m1_success=c["messages"][0]["success"], m1_failed_attempts=c["messages"][0]["failed_attempts"]))
    out["early_detour"] = dict(eligible_cells=eligible, cells=early, first_attempt_success=sum(e["first_attempt_success"] for e in early),
                               first_attempt_failed=sum(not e["first_attempt_success"] for e in early))
    # false downs
    out["false_down"] = dict(comparable_total=sum(c["false_down"] for c in comp),
                             noncomparable={c["folder"]: c["false_down"] for c in cells if not c["comparable"]})
    # cost (comparable cells; nearest-rank median like analysis.json)
    cost = {}
    for m in METHODS:
        cs = [c for c in comp if c["method"] == m]
        cost[m] = {k: dict(median=nearest([c["cost"][k] for c in cs], .5), min=min(c["cost"][k] for c in cs), max=max(c["cost"][k] for c in cs),
                           total=sum(c["cost"][k] for c in cs)) for k in ("probes", "control_bytes", "control_frames", "data_bytes", "connects", "connects_ok")}
    e = [c for c in comp if c["method"] == "exit_link"]
    delivered = sum(x["success"] for c in e for x in c["messages"])
    by_cond = {}
    for cond in plan["conditions"]:
        cs = [c for c in e if c["condition"] == cond]
        by_cond[cond] = dict(cells=len(cs), probes=[min(c["cost"]["probes"] for c in cs), max(c["cost"]["probes"] for c in cs)],
                             control_bytes=[min(c["cost"]["control_bytes"] for c in cs), max(c["cost"]["control_bytes"] for c in cs)],
                             connects=[min(c["cost"]["connects"] for c in cs), max(c["cost"]["connects"] for c in cs)])
    out["cost"] = dict(by_method=cost, exit_link_by_condition=by_cond, exit_link_delivered=delivered,
                       exit_link_control_bytes_per_delivered=cost["exit_link"]["control_bytes"]["total"] / delivered,
                       observation_window_seconds=plan["settings"]["observation_window_seconds"])
    # excluded cells
    out["excluded"] = [dict(cell=c["folder"], condition=c["condition"], method=c["method"], block=c["block"], cleanup=c["cleanup"],
                            timing_valid=c["timing_valid"], successes=sum(x["success"] for x in c["messages"]),
                            m1_arrival_ms=c["messages"][0]["arrival_ms"], m1_failed_attempts=c["messages"][0]["failed_attempts"],
                            false_down=c["false_down"], partner_successes={m: sum(x["success"] for x in blocks[(c["condition"], c["block"])][m]["messages"]) for m in METHODS})
                       for c in cells if not c["comparable"]]
    # latency selection bias
    def lat(x):
        return x["arrival_ms"] if x["success"] else math.inf
    sel = {}
    for m in METHODS:
        ms = [x for c in comp if c["method"] == m for x in c["messages"]]
        ok = [x["arrival_ms"] for x in ms if x["success"]]
        cen = [lat(x) for x in ms]
        sel[m] = dict(success_only_p50=nearest(ok, .5), success_only_p90=nearest(ok, .9), success_n=len(ok),
                      censored_p50=None if nearest(cen, .5) == math.inf else nearest(cen, .5),
                      censored_p90=None if nearest(cen, .9) == math.inf else nearest(cen, .9), messages=len(ms))
    full = [k for k, v in blocks.items() if len(v) == 4 and all(x["comparable"] for x in v.values())]
    common = [(k, p) for k in full for p in range(3) if all(blocks[k][m]["messages"][p]["success"] for m in METHODS)]
    sel_common = {m: dict(p50=nearest([blocks[k][m]["messages"][p]["arrival_ms"] for k, p in common], .5),
                          p90=nearest([blocks[k][m]["messages"][p]["arrival_ms"] for k, p in common], .9),
                          mean=sum(blocks[k][m]["messages"][p]["arrival_ms"] for k, p in common) / len(common)) for m in METHODS}
    out["selection_bias"] = dict(by_method=sel, common_all_four=dict(messages=len(common), blocks=len(full), by_method=sel_common))
    # C5 restart timing (message 1)
    c5 = {}
    for cond in [k for k in plan["conditions"] if plan["conditions"][k]["kind"] == "restart"]:
        cs = [c for c in cells if c["condition"] == cond]
        starts = [r["started_ms"] for c in cs for r in c["restarts"]]
        req = [r["requested_ms"] for c in cs for r in c["restarts"]]
        f = [c for c in cs if c["method"] == "fixed_retry"]
        c5[cond] = dict(restart_at_s=plan["conditions"][cond]["restart_at"], node_started_ms=[min(starts), max(starts)], requested_ms=[min(req), max(req)],
                        fixed_attempt_ms=[[min(c["messages"][0]["attempts"][i]["t_ms"] for c in f if len(c["messages"][0]["attempts"]) > i),
                                           max(c["messages"][0]["attempts"][i]["t_ms"] for c in f if len(c["messages"][0]["attempts"]) > i)]
                                          for i in range(max(len(c["messages"][0]["attempts"]) for c in f))],
                        m1_success={m: sum(c["messages"][0]["success"] for c in cs if c["method"] == m) for m in METHODS},
                        cells_per_method={m: sum(1 for c in cs if c["method"] == m) for m in METHODS})
    out["c5"] = c5
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-dir", type=Path, required=True)
    ap.add_argument("--audit-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prereg", type=Path, default=Path("docs/ten-floor-robust-study-design.md"))
    a = ap.parse_args()
    d = a.main_dir.resolve()
    plan = load(d / "plan.json")
    if plan["protocol_version"] != "ten_floor_robust_v1" or plan["stage"] != "main" or plan["status"] != "completed" or len(plan["completed"]) != len(plan["schedule"]):
        raise SystemExit("not a completed ten_floor_robust_v1 main plan")
    analysis = load(d / "analysis.json")
    if analysis["run_id"] != plan["run_id"]:
        raise SystemExit("analysis.json run_id differs from plan")
    if lf_sha256(a.prereg) != plan["preregistration_sha256"]:
        raise SystemExit("pre-registration document hash differs from plan")
    cells = []
    for key in sorted(plan["completed"], key=int):
        entry = plan["completed"][key]
        trial_path = d / entry["folder"] / "trial.json"
        if sha256(trial_path) != entry["sha256"]:
            raise SystemExit(f"{entry['folder']}: trial.json differs from the plan checkpoint")
        row = cell_row(int(key), entry, load(trial_path), plan["schedule"])
        if row["method"] == "exit_link" and row["messages"][0]["attempts"] and row["messages"][0]["attempts"][0]["kind"] != "P" \
                and row["messages"][0]["attempts"][0]["t_ms"] < 200:
            row["_suspect_ms"] = first_suspect(d / entry["folder"], load(trial_path)["t0_perf_ns"])
        cells.append(row)
    derived = derive(cells, plan)
    for c in cells:
        c.pop("_suspect_ms", None)
    audit = a.audit_dir.resolve()
    s = plan["settings"]
    out = {
        "schema": "exit-link-ten-floor-robust-web-v1",
        "study": "ten_floor_robust_v1",
        "profile": "10f",
        "label": "강건성·공정성 보완 연구 (352셀 · ten_floor_robust_v1)",
        "provenance": {
            "source_dir": f"data/measured/ten-floor-robust/{d.name}",
            "files": {name: {"file": name, "sha256": sha256(d / name)} for name in ("plan.json", "analysis.json", "mechanism.json", "MANIFEST.sha256")},
            "preregistration": {"file": a.prereg.as_posix(), "sha256_lf": plan["preregistration_sha256"]},
            "audit": {"dir": f"Documents/EXIT-LINK-AUDIT/{audit.name}",
                      "findings": {"file": "AUDIT_FINDINGS.md", "sha256": sha256(audit / "AUDIT_FINDINGS.md")},
                      "copy_manifest": {"file": "COPY_MANIFEST.sha256", "sha256": sha256(audit / "COPY_MANIFEST.sha256")}},
        },
        "plan": {
            "run_id": plan["run_id"], "stage": plan["stage"], "status": plan["status"], "seed": plan["seed"],
            "cells_planned": plan["cells_planned"], "cells_completed": len(plan["completed"]), "messages_per_cell": plan["messages_per_cell"],
            "blocks": plan["blocks"], "methods": plan["methods"], "conditions": plan["conditions"],
            "aborted": plan["aborted"], "resumes": plan["resumes"], "git_commit": plan["git_commit"],
            "schedule_sha256": plan["schedule_sha256"], "settings_sha256": plan["settings_sha256"],
            "preregistration_sha256": plan["preregistration_sha256"], "frozen_manifest": plan["frozen_manifest"],
            "noncomparable_stop": plan["noncomparable_stop"], "prepared_at": plan["prepared_at"],
            "settings": {k: s[k] for k in ("primary_route", "backup_route", "ttl", "max_retries", "observation_window_seconds", "send_offsets_seconds",
                                           "node_hop_timeout_seconds", "connect_timeout_seconds", "hold_seconds", "heartbeat", "retry")},
        },
        "analysis": analysis,
        "cells": cells,
        "derived": derived,
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print("wrote", a.out, len(cells), "cells", a.out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
