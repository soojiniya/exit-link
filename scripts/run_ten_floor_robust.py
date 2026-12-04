"""CLI of the robust/fairness supplementary study (ten_floor_robust_v1).

  prepare    --dir D --stage pilot|main     (main refuses unless the pre-registration is frozen)
  execute    --dir D --max-cells N [--resume]
  mechanism  --dir D --out F.json            (pilot report: implementation checks only)
  oracle     --out F.json                    (static predictions, no processes)
  schedule   --stage pilot|main              (print block order + balance, no processes)
  ready                                      (main-plan readiness checks, writes nothing)
  analyze    --dir D --out F.json            (pre-registered main-study analysis; main plans only)
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from exit_link_robust import analysis, oracle, runner  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare"); p.add_argument("--dir", required=True); p.add_argument("--stage", required=True, choices=runner.STAGES)
    e = sub.add_parser("execute"); e.add_argument("--dir", required=True); e.add_argument("--max-cells", type=int, required=True)
    e.add_argument("--resume", action="store_true")
    m = sub.add_parser("mechanism"); m.add_argument("--dir", required=True); m.add_argument("--out", required=True)
    o = sub.add_parser("oracle"); o.add_argument("--out", required=True)
    s = sub.add_parser("schedule"); s.add_argument("--stage", required=True, choices=runner.STAGES)
    sub.add_parser("ready")
    a = sub.add_parser("analyze"); a.add_argument("--dir", required=True); a.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        plan = runner.prepare(args.dir, args.stage)
        print(json.dumps(dict(run_id=plan["run_id"], stage=plan["stage"], cells=plan["cells_planned"],
                              schedule_sha256=plan["schedule_sha256"], preregistration_sha256=plan["preregistration_sha256"],
                              preregistration_frozen=plan["preregistration_frozen"]), indent=1))
    elif args.command == "execute":
        plan = asyncio.run(runner.execute(args.dir, args.max_cells, resume=args.resume))
        print(json.dumps(dict(status=plan["status"], completed=len(plan["completed"]), planned=plan["cells_planned"],
                              aborted=len(plan["aborted"])), indent=1))
    elif args.command == "mechanism":
        report = analysis.mechanism_report(args.dir)
        Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(dict(cells=report["cells"], planned=report["planned"], problems=report["problems"]), indent=1))
    elif args.command == "oracle":
        tables = oracle.failure_tables()
        Path(args.out).write_text(json.dumps(tables, indent=1), encoding="utf-8")
        print(json.dumps(tables["double_totals"]))
    elif args.command == "ready":
        readiness = runner.check_main_ready()
        print(json.dumps(readiness, indent=1))
        sys.exit(0 if readiness["ready"] else 2)
    elif args.command == "analyze":
        report = analysis.main_report(args.dir)
        Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print(json.dumps(dict(cells=report["cells_completed"], noncomparable=len(report["noncomparable_cells"])), indent=1))
    elif args.command == "schedule":
        schedule = runner.build_schedule(args.stage)
        balance = runner.order_balance(schedule)
        print(json.dumps(dict(cells=len(schedule), blocks=len(schedule) // 4, schedule_sha256=runner.canonical_sha256(schedule),
                              balance_values=sorted(set(balance.values()))), indent=1))


if __name__ == "__main__":
    main()
