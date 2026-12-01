"""10f pilot runner (ten_floor_v1). Never touches fair_retry plans or data.

    python scripts/run_ten_floor.py prepare --dir data/measured/ten-floor/<run> [--repetitions 1] [--only single_failure ...]
    python scripts/run_ten_floor.py execute --dir data/measured/ten-floor/<run> --max-cells 16
    python scripts/run_ten_floor.py summarize --dir data/measured/ten-floor/<run>
    python scripts/run_ten_floor.py audit --dir data/measured/ten-floor/<run>    (raw logs vs trial.json)
    python scripts/run_ten_floor.py report --dir data/measured/ten-floor/<run>   (rates, same denominators)

Pre-registered pilot variants (recorded in plan.json before any cell runs):
    --variant NAME --design TEXT
    --connect-timeout 0.3              forwarding connect limit for BOTH methods (default: none)
    --wait-mode baseline|equal_pause   retry waiting (default baseline)
    --hold-mode first_transmission|persistent   in-flight hold at N8 (default first_transmission)
"""
import argparse
import asyncio
import json
from pathlib import Path

from exit_link.experiments import ten_floor


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "execute", "summarize", "audit", "report"))
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--only", nargs="*", default=None, help="conditions or condition:timing to include")
    parser.add_argument("--connect-timeout", type=float, default=None)
    parser.add_argument("--max-cells", type=int, default=1)
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--design", default=None)
    parser.add_argument("--wait-mode", choices=("baseline", "equal_pause"), default=None)
    parser.add_argument("--hold-mode", choices=("first_transmission", "persistent"), default=None)
    parser.add_argument("--out", type=Path, default=None, help="audit/report: also write UTF-8 JSON here (never overwrites)")
    args = parser.parse_args()
    if args.command == "prepare":
        settings = json.loads(json.dumps(ten_floor.SETTINGS))
        if args.connect_timeout is not None:
            settings["connect_timeout_seconds"] = args.connect_timeout
        if args.wait_mode:
            settings["retry_policy"]["shared"]["wait_mode"] = args.wait_mode
        if args.hold_mode:
            settings["inflight_hold"]["mode"] = args.hold_mode
        only = None
        if args.only:
            only = [tuple(item.split(":")) if ":" in item else item for item in args.only]
        plan = ten_floor.prepare(args.dir, args.repetitions, args.seed, only=only, settings=settings,
                                 variant=args.variant, design=args.design)
        print(json.dumps(dict(variant=plan["variant"], strata=len(plan["strata"]), repetitions=plan["repetitions"],
                              cells=len(plan["schedule"]), building_id=plan["building_id"],
                              topology_id=plan["topology_id"]), indent=1))
    elif args.command == "execute":
        plan = asyncio.run(ten_floor.execute(args.dir, args.max_cells))
        print(json.dumps(dict(status=plan["status"], completed=len(plan["completed"]), cells=len(plan["schedule"]))))
    elif args.command == "summarize":
        for row in ten_floor.summarize(args.dir):
            print(json.dumps(row, ensure_ascii=False))
    elif args.command == "audit":
        total, bad, cells = 0, 0, []
        for cell in sorted(args.dir.glob("t*")):
            if (cell / "trial.json").exists():
                result = ten_floor.audit_cell(cell)
                total += result["checks"]
                bad += len(result["mismatches"])
                cells.append(result)
                print(json.dumps(dict(cell=result["cell"], checks=result["checks"], mismatches=result["mismatches"]),
                                 ensure_ascii=False))
        summary = dict(audit_checks=total, mismatches=bad, cells=len(cells))
        print(json.dumps(summary))
        write(args.out, dict(summary=summary, cells=cells))
    else:
        result = ten_floor.report(args.dir)
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        write(args.out, result)


def write(path, value):
    if path is None:
        return
    if path.exists():
        raise SystemExit(f"{path} exists; reports are never overwritten")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
