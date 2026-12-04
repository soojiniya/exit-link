"""Build the 10f REPLAY cases (frontend/public/replay-10f) from the 10f main-study raw records. Read-only on the study.

    python scripts/build_ten_floor_replay.py --main-dir data/measured/ten-floor/main-20261201 --out frontend/public/replay-10f

Selection rule (fixed here, not chosen by outcome): the block-0 (repetition 0) cell of each listed
stratum and method of the pre-registered main study. Every event comes from the cell's node logs
(*.jsonl.gz, verified against p/log_manifest.json) inside the observation window; offsets are
(benchmark_perf_ns - window_start_perf_ns) / 1e6 ms, as in the 3f replay cases. Instrumentation rows
(state_updated, benchmark_control_frame, benchmark_probe_attempt, benchmark_connect) are not replayed.
Message results are copied from trial.json. The format is exit-link-replay-v1 (frontend/src/domain/replayEngine.ts).
`npm run verify:ten-floor-source` re-checks every case against the same raw files.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMUNICATION = ROOT / "src" / "exit_link" / "data" / "simulation" / "communication_10f.json"
INSTRUMENTATION = {"state_updated", "benchmark_control_frame", "benchmark_probe_attempt", "benchmark_connect"}
KEEP = ["node", "event", "message_id", "route", "next_node", "from_node", "attempt", "excluded_links",
        "neighbor", "status", "previous", "reason", "code", "detail"]
METHOD = {"exit_link": "EXIT-LINK", "fixed_retry": "Fixed+Retry"}
SHORT_METHOD = {"exit_link": "EXIT", "fixed_retry": "F+R"}
CONDITION = {"normal": "정상", "single_failure": "단일 장애", "sequential_failures": "연속 장애", "no_route": "경로 없음", "restart": "재시작"}
TIMING = {"none": "", "before_send": "전송 전", "inflight": "전송 중"}
# (design, cell folder) — block 0 of the pre-registered schedule; see plan.json schedule[index].repetition == 0
CASES = [
    ("basic", "t011"),  # normal · EXIT-LINK
    ("basic", "t006"),  # single_failure before_send · EXIT-LINK
    ("basic", "t007"),  # single_failure before_send · Fixed+Retry
    ("basic", "t009"),  # single_failure inflight · EXIT-LINK
    ("basic", "t001"),  # sequential_failures before_send · EXIT-LINK
    ("basic", "t013"),  # sequential_failures inflight · EXIT-LINK
    ("basic", "t005"),  # no_route · EXIT-LINK
    ("basic", "t003"),  # restart before_send · EXIT-LINK
    ("basic", "t002"),  # restart before_send · Fixed+Retry
    ("supplementary", "t002"),  # restart before_send · Fixed+Retry with the equal 0.5 s pause
]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_plan(main, design):
    return json.loads((main / design / "plan.json").read_text(encoding="utf-8-sig"))


def node_events(cell):
    manifest = json.loads((cell / "p" / "log_manifest.json").read_text(encoding="utf-8"))
    rows, hashes = [], {}
    for entry in manifest["logs"]:
        gz = cell / "p" / entry["gz"]
        if sha256(gz) != entry["gz_sha256"]:
            raise SystemExit(f"{gz} differs from log_manifest.json")
        raw = gzip.decompress(gz.read_bytes())
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise SystemExit(f"{gz} does not decompress to the recorded raw log")
        hashes[entry["log"]] = entry["sha256"]
        for line in raw.decode("utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows, hashes


def build(main, design, folder):
    plan = load_plan(main, design)
    index = next(int(k) for k, v in plan["completed"].items() if v["folder"] == folder)
    spec = plan["schedule"][index]
    if spec["repetition"] != 0:
        raise SystemExit(f"{design}/{folder} is not a block-0 cell")
    cell = main / design / folder
    if sha256(cell / "trial.json") != plan["completed"][str(index)]["sha256"]:
        raise SystemExit(f"{design}/{folder}/trial.json differs from its checkpoint")
    trial = json.loads((cell / "trial.json").read_text(encoding="utf-8"))
    ws, we = trial["window_start_perf_ns"], trial["observation_ended_perf_ns"]
    off = lambda ns: round((ns - ws) / 1e6, 4)
    rows, log_hashes = node_events(cell)
    events = []
    for fault in trial["faults"]:
        events.append({"event": "fault_confirmed", "node": fault["node"], "offset_ms": off(fault["confirmed_perf_ns"])})
    for row in rows:
        if row.get("event") in INSTRUMENTATION or "benchmark_perf_ns" not in row:
            continue
        if not ws <= row["benchmark_perf_ns"] <= we:
            continue
        event = {k: row[k] for k in KEEP if k in row}
        event["offset_ms"] = off(row["benchmark_perf_ns"])
        events.append(event)
    events.sort(key=lambda e: (e["offset_ms"], 0 if e["event"] == "fault_confirmed" else 1))
    for i, e in enumerate(events):
        e["seq"] = i
    messages = []
    for m in sorted(trial["messages"], key=lambda x: x["position"]):
        raw = m.get("raw_response") or {}
        messages.append({
            "position": m["position"],
            "message_id": m["message_id"],
            "started_offset_ms": off(m["started_perf_ns"]),
            "result": {
                "ack": m["ack_received"], "error": (m.get("error") or {}).get("code") if isinstance(m.get("error"), dict) else m.get("error"),
                "route": m.get("ack_route"), "retries": raw.get("retries", max(0, (m.get("attempt_count") or 1) - 1)),
                "client_elapsed_ms": m["client_elapsed_ms"], "delivered_observed": m["delivered_observed"],
                "destination_received_count": m.get("destination_received_count"),
                "primary_endpoint": m["primary_endpoint"], "ack_within_deadline": m["ack_within_deadline"],
                "first_arrival_ms": m.get("first_arrival_ms"), "outcome": m["outcome"],
            },
            "attempts": [{"number": a["number"], "route": a["route"], "duration_ms": a["duration_ms"], "outcome": a["outcome"]}
                         for a in m.get("attempts") or []],
        })
    topology = json.loads(COMMUNICATION.read_text(encoding="utf-8"))
    case_id = f"{design}-{folder}"
    timing = TIMING.get(spec["fault_timing"], "")
    short_timing = {"before_send": "전", "inflight": "중"}.get(spec["fault_timing"], "")
    title = f'{CONDITION[spec["condition"]]}{"·" + short_timing if short_timing else ""} {SHORT_METHOD[spec["method"]]}'
    if design == "supplementary":
        title += " · 0.5초 대기"
    acks = sum(bool(m["result"]["ack"]) for m in messages)
    case = {
        "schema": "exit-link-replay-v1",
        "data_kind": "stored_trial_replay",
        "live": False,
        "provenance": {"source_cell": f"{design}/{folder}", "source_path": f"data/measured/ten-floor/{main.name}/{design}/{folder}",
                       "study": plan["purpose"], "run_id": plan["run_id"], "schedule_index": index,
                       "trial_sha256": sha256(cell / "trial.json"), "log_manifest_sha256": sha256(cell / "p" / "log_manifest.json"),
                       "node_log_sha256": log_hashes},
        "cell": {"cell": case_id, "method": spec["method"], "condition": spec["condition"], "fault_timing": spec["fault_timing"],
                 "valid": True, "experiment_id": trial["experiment_id"], "design": design, "repetition": spec["repetition"]},
        "clock": {"basis": "benchmark_perf_ns", "observation_end_offset_ms": off(we)},
        "topology": {"nodes": [{"id": n["id"], "location_id": n["location_id"]} for n in topology["nodes"]],
                     "edges": [[e["source"], e["target"]] for e in topology["edges"]]},
        "messages": messages,
        "events": events,
        "not_recorded": [
            {"scope": "heartbeat", "text": "상대 노드별 heartbeat 프레임 전송 성공은 기록되지 않았습니다. 링크별 heartbeat 애니메이션을 제공하지 않습니다."},
            {"scope": "instrumentation", "text": "계측 행(state_updated·benchmark_*)은 재생하지 않습니다. 연결 시간 계측은 원본 로그에 있습니다."},
            {"scope": "node", "text": "실험 기록에 없는 노드 상태는 미관측으로 표시합니다."},
        ],
    }
    long = f'{CONDITION[spec["condition"]]}{f"({timing})" if timing else ""} · {METHOD[spec["method"]]}'
    entry = {"id": case_id, "title": title, "description": f"{long} · 10층 본 실험 {design} 블록 0 · 메시지 3건 중 ACK {acks}건", "file": f"{case_id}.json"}
    return case, entry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    main_dir = args.main_dir.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    entries = []
    for design, folder in CASES:
        case, entry = build(main_dir, design, folder)
        (args.out / entry["file"]).write_text(json.dumps(case, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        entries.append(entry)
        print(entry["id"], entry["title"], len(case["events"]), "events")
    manifest = {"schema": "exit-link-replay-manifest-v1", "profile": "10f",
                "source": f"data/measured/ten-floor/{main_dir.name}", "selection": "pre-registered main study, block 0 (repetition 0) cell of each listed stratum and method",
                "cases": entries}
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
