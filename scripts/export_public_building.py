"""Write the 10f building served by GET /api/v1/building as a static JSON for the public read-only site.

The public site shows 10f from recorded data only (no API, no WebSocket). Its Digital Twin and
Network Monitor still need the building definition, so this script asks the real backend for the
exact response body of GET /api/v1/building (Backend.building_view(), serialised the way FastAPI
serialises it) and writes it unchanged. Nothing is typed in by hand.

- Reads only packaged simulation data (src/exit_link/data/simulation/*_10f.json) via the backend.
- Starts no TCP node, opens no port, writes no history (persistence and monitor off).
- Writes frontend/src/data/building/building-10f.json; --check compares without writing.

Usage (project root):
    .venv/Scripts/python.exe scripts/export_public_building.py           # write
    .venv/Scripts/python.exe scripts/export_public_building.py --check   # exit 1 if different
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "src" / "data" / "building" / "building-10f.json"
PROFILE = "10f"


def building_view(profile=PROFILE):
    """The JSON body GET /api/v1/building returns for this profile."""
    from fastapi.encoders import jsonable_encoder

    from exit_link.api.runtime import Backend
    from exit_link.api.security import ApiSettings

    settings = ApiSettings(profile=profile, monitor_enabled=False, persistence_enabled=False,
                           experiments_enabled=False, control_token=None)
    return jsonable_encoder(Backend(settings).building_view())


def render(view):
    return json.dumps(view, ensure_ascii=False, indent=1) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare the file with the backend; do not write")
    args = parser.parse_args(argv)
    view = building_view()
    if args.check:
        current = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
        same = current == view
        print(f"{OUT.relative_to(ROOT).as_posix()}: {'matches' if same else 'DIFFERS from'} backend building_view({PROFILE})")
        return 0 if same else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(view), encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT).as_posix()} · building {view['building']['building_id']} · "
          f"floors {len(view['floors'])} · places {len(view['building']['nodes'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
