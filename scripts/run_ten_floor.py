"""10f runner (ten_floor_v1). Never touches fair_retry plans or data.

Pre-registered main study / rehearsal (designs fixed in experiments/ten_floor.py DESIGNS):
    python scripts/run_ten_floor.py prepare-registered --design basic --stage main --dir <run>/basic
    python scripts/run_ten_floor.py prepare-registered --design basic --stage rehearsal --blocks 2 --dir <run>/basic
    python scripts/run_ten_floor.py execute --dir <plan> --max-cells 400 [--resume]
    python scripts/run_ten_floor.py audit   --dir <plan> --out <plan>-audit.json     (raw logs vs trial.json)
    python scripts/run_ten_floor.py report  --dir <plan> --out <plan>-report.json    (descriptive, same denominators)
    python scripts/run_ten_floor.py analyze --dir <plan> --out <plan>-analysis.json  (pre-registered paired analysis)
    python scripts/run_ten_floor.py compare-wait --dir <basic plan> --dir2 <supplementary plan> --out <file>
    python scripts/run_ten_floor.py manifest --dir <run root> [--verify]              (sha256 of every file)

Pilot plans (free variants, stage "pilot"):
    python scripts/run_ten_floor.py prepare --dir <plan> [--repetitions N] [--only ...] [--connect-timeout X]
        [--wait-mode baseline|equal_pause] [--hold-mode first_transmission|persistent] [--variant NAME --design TEXT]
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from exit_link.experiments import ten_floor, ten_floor_analysis

MANIFEST = "MANIFEST.sha256"


def write(path, value):
    if path is None:
        return
    if path.exists():
        raise SystemExit(f"{path} exists; outputs are never overwritten")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def manifest(root, verify):
    root = root.resolve()
    target = root / MANIFEST
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != MANIFEST)
    lines = []
    for path in files:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  {path.stat().st_size}  {path.relative_to(root).as_posix()}")
    if verify:
        recorded = target.read_text(encoding="utf-8").splitlines()
        missing = sorted(set(recorded) - set(lines))
        extra = sorted(set(lines) - set(recorded))
        print(json.dumps(dict(files=len(recorded), ok=not missing and not extra, changed_or_missing=missing[:20],
                              unexpected=extra[:20])))
        if missing or extra:
            raise SystemExit(1)
    else:
        if target.exists():
            raise SystemExit(f"{target} exists; manifests are never overwritten")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(json.dumps(dict(files=len(lines), bytes=sum(p.stat().st_size for p in files), manifest=str(target))))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "prepare-registered", "execute", "summarize", "audit", "report",
                                            "analyze", "compare-wait", "manifest"))
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--dir2", type=Path, default=None)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--only", nargs="*", default=None, help="conditions or condition:timing to include")
    parser.add_argument("--connect-timeout", type=float, default=None)
    parser.add_argument("--max-cells", type=int, default=1)
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--design", default=None)
    parser.add_argument("--stage", choices=("main", "rehearsal"), default=None)
    parser.add_argument("--blocks", type=int, default=None)
    parser.add_argument("--resume", action="store_true", help="record interrupted cells as aborted and continue")
    parser.add_argument("--min-free-gb", type=float, default=5.0)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--wait-mode", choices=("baseline", "equal_pause"), default=None)
    parser.add_argument("--hold-mode", choices=("first_transmission", "persistent"), default=None)
    parser.add_argument("--out", type=Path, default=None, help="also write UTF-8 JSON here (never overwrites)")
    args = parser.parse_args()
    if args.command == "prepare":
        settings = json.loads(json.dumps(ten_floor.SETTINGS))
        if args.connect_timeout is not None:
            settings["connect_timeout_seconds"] = args.connect_timeout
        if args.wait_mode:
            settings["retry_policy"]["shared"]["wait_mode"] = args.wait_mode
        if args.hold_mode:
            settings["inflight_hold"]["mode"] = args.hold_mode
        only = [tuple(item.split(":")) if ":" in item else item for item in args.only] if args.only else None
        plan = ten_floor.prepare(args.dir, args.repetitions, args.seed, only=only, settings=settings,
                                 variant=args.variant, design=args.design)
        print(json.dumps(dict(stage=plan["stage"], variant=plan["variant"], strata=len(plan["strata"]),
                              repetitions=plan["repetitions"], cells=len(plan["schedule"])), indent=1))
    elif args.command == "prepare-registered":
        plan = ten_floor.prepare_registered(args.dir, args.design, args.stage, args.blocks)
        print(json.dumps(dict(stage=plan["stage"], design=plan["registered_design"], run_id=plan["run_id"],
                              strata=len(plan["strata"]), blocks=plan["repetitions"], cells=len(plan["schedule"]),
                              messages=3 * len(plan["schedule"]), schedule_sha256=plan["schedule_sha256"],
                              registered_schedule_sha256=plan["registered_schedule_sha256"],
                              settings_sha256=plan["settings_sha256"]), indent=1))
    elif args.command == "execute":
        plan = asyncio.run(ten_floor.execute(args.dir, args.max_cells, resume=args.resume,
                                             min_free_bytes=int(args.min_free_gb * 2**30)))
        print(json.dumps(dict(status=plan["status"], completed=len(plan["completed"]), cells=len(plan["schedule"]),
                              aborted=len(plan.get("aborted", [])))))
    elif args.command == "summarize":
        for row in ten_floor.summarize(args.dir):
            print(json.dumps(row, ensure_ascii=False))
    elif args.command == "audit":
        plan, cells = ten_floor.completed_cells(args.dir)
        total, bad, results = 0, 0, []
        for index, (folder, _) in sorted(cells.items()):
            result = ten_floor.audit_cell(folder)
            total += result["checks"]
            bad += len(result["mismatches"])
            results.append(result)
            print(json.dumps(dict(cell=result["cell"], checks=result["checks"], mismatches=result["mismatches"]),
                             ensure_ascii=False))
        summary = dict(audit_checks=total, mismatches=bad, cells=len(results),
                       aborted_not_counted=[a["folder"] for a in plan.get("aborted", [])])
        print(json.dumps(summary))
        write(args.out, dict(summary=summary, cells=results))
    elif args.command == "report":
        result = ten_floor.report(args.dir)
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        write(args.out, result)
    elif args.command == "analyze":
        result = ten_floor_analysis.analyze(args.dir)
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        write(args.out, result)
    elif args.command == "compare-wait":
        result = ten_floor_analysis.compare_fixed_retry_wait(args.dir, args.dir2)
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        write(args.out, result)
    else:
        manifest(args.dir, args.verify)


if __name__ == "__main__":
    main()
