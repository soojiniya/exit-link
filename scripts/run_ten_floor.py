"""10f pilot runner (ten_floor_v1). Never touches fair_retry plans or data.

    python scripts/run_ten_floor.py prepare --dir data/measured/ten-floor/<run> [--repetitions 1] [--only single_failure ...]
    python scripts/run_ten_floor.py execute --dir data/measured/ten-floor/<run> --max-cells 16
    python scripts/run_ten_floor.py summarize --dir data/measured/ten-floor/<run>

Optional overrides for pilot evaluation (recorded in plan.json):
    --connect-timeout 0.3      opt-in forwarding connect limit (default: none)
"""
import argparse
import asyncio
import json
from pathlib import Path

from exit_link.experiments import ten_floor


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "execute", "summarize"))
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--only", nargs="*", default=None, help="conditions or condition:timing to include")
    parser.add_argument("--connect-timeout", type=float, default=None)
    parser.add_argument("--max-cells", type=int, default=1)
    args = parser.parse_args()
    if args.command == "prepare":
        settings = json.loads(json.dumps(ten_floor.SETTINGS))
        if args.connect_timeout is not None:
            settings["connect_timeout_seconds"] = args.connect_timeout
        only = None
        if args.only:
            only = [tuple(item.split(":")) if ":" in item else item for item in args.only]
        plan = ten_floor.prepare(args.dir, args.repetitions, args.seed, only=only, settings=settings)
        print(json.dumps(dict(cells=len(plan["schedule"]), building_id=plan["building_id"],
                              topology_id=plan["topology_id"]), indent=1))
    elif args.command == "execute":
        plan = asyncio.run(ten_floor.execute(args.dir, args.max_cells))
        print(json.dumps(dict(status=plan["status"], completed=len(plan["completed"]), cells=len(plan["schedule"]))))
    else:
        for row in ten_floor.summarize(args.dir):
            print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
