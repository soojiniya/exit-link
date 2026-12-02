"""Copy the 10f main-study analysis results into the frontend (frontend/src/data/study/ten-floor-main-study.json). Read-only on the study.

    python scripts/build_ten_floor_study_web.py --main-dir data/measured/ten-floor/main-20261201 --out frontend/src/data/study/ten-floor-main-study.json

The analysis, report and exploratory wait-comparison JSON files written by
`scripts/run_ten_floor.py analyze/report/compare-wait` are embedded verbatim (no number is recomputed or rounded here),
together with the SHA-256 of every source file and the plan identifiers (run_id, schedule, settings and
pre-registration hashes). `npm run verify:ten-floor-source` compares the embedded copies with the source files again.
The 10f study is a separate study; nothing from the 3f fair_retry_v1 study is read or written.
"""
import argparse
import hashlib
import json
from pathlib import Path

SOURCES = {
    "basic_analysis": "basic-analysis.json",
    "basic_report": "basic-report.json",
    "supplementary_analysis": "supplementary-analysis.json",
    "supplementary_report": "supplementary-report.json",
    "compare_wait": "compare-wait.json",
}
PLANS = {"basic": "basic/plan.json", "supplementary": "supplementary/plan.json"}
SETTINGS_KEYS = ("source", "destination", "initial_route", "ttl", "max_retries", "max_attempts", "client_timeout_seconds",
                 "observation_window_seconds", "connect_timeout_seconds", "node_hop_timeout_seconds", "relay_delay_seconds",
                 "send_offsets_seconds", "secondary_fault_or_restart_seconds", "faults")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--commit", default="1bf46970d7fe0c2d8b75d0b73724ac1ddb9f27fc")
    args = parser.parse_args()
    main_dir = args.main_dir.resolve()
    plans = {}
    for design, rel in PLANS.items():
        plan = load(main_dir / rel)
        if plan["stage"] != "main" or plan["status"] != "completed" or len(plan["completed"]) != len(plan["schedule"]):
            raise SystemExit(f"{rel}: not a completed main-study plan")
        settings = plan["settings"]
        plans[design] = {
            "purpose": plan["purpose"], "stage": plan["stage"], "run_id": plan["run_id"], "registered_design": plan["registered_design"],
            "status": plan["status"], "cells_planned": len(plan["schedule"]), "cells_completed": len(plan["completed"]),
            "aborted": plan["aborted"], "resumes": plan["resumes"], "repetitions": plan["repetitions"], "seed": plan["seed"],
            "schedule_sha256": plan["schedule_sha256"], "registered_schedule_sha256": plan["registered_schedule_sha256"],
            "settings_sha256": plan["settings_sha256"], "preregistration": plan.get("preregistration"),
            "preregistration_sha256": plan["preregistration_sha256"],
            "noncomparable_cells": sorted(v["folder"] for v in plan["completed"].values() if not v["comparable"]),
            "settings": {
                **{k: settings.get(k) for k in SETTINGS_KEYS if k in settings},
                "deadline_seconds": settings["retry_policy"]["shared"]["deadline_seconds"],
                "wait_mode": settings["retry_policy"]["shared"]["wait_mode"],
                "equal_pause_seconds": settings["retry_policy"]["shared"].get("equal_pause_seconds"),
                "heartbeat": settings["heartbeat"],
                "inflight_hold": {k: settings["inflight_hold"][k] for k in ("node", "seconds", "mode")},
            },
        }
    out = {
        "schema": "exit-link-ten-floor-study-web-v1",
        "study": "ten_floor_main_study",
        "profile": "10f",
        "label": "10층 본 실험(사전등록) · 기본 비교 320셀 + 재시작 보완 비교 80셀",
        "provenance": {
            "source_dir": f"data/measured/ten-floor/{main_dir.name}",
            "code_commit": args.commit,
            "files": {key: {"file": name, "sha256": sha256(main_dir / name)} for key, name in SOURCES.items()},
            "plans": {design: {"file": rel, "sha256": sha256(main_dir / rel)} for design, rel in PLANS.items()},
        },
        "plans": plans,
        **{key: load(main_dir / name) for key, name in SOURCES.items()},
        # raw logs vs trial.json audit: only the summary lines (the per-cell check lists stay in the source files)
        "audits": {design: {"file": f"{design}-audit.json", "sha256": sha256(main_dir / f"{design}-audit.json"),
                            "summary": load(main_dir / f"{design}-audit.json")["summary"]} for design in PLANS},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("wrote", args.out, {d: (p["cells_completed"], p["schedule_sha256"][:12]) for d, p in plans.items()})


if __name__ == "__main__":
    main()
