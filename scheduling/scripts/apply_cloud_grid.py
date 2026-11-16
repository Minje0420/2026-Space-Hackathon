"""Write GK2A pre-pass or on-board look-ahead cloud values into a scheduling request.

Example:
  python scripts/apply_cloud_grid.py --request examples/request.json ^
      --windows examples/input/observation_windows.csv --grid my_gk2a_cloud.csv ^
      --target pre_pass --output my_request_with_cloud.json
"""
import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.cloud_inputs import window_cloud_from_grid


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--request", required=True, type=Path)
    ap.add_argument("--windows", required=True, type=Path, help="observation_windows.csv")
    ap.add_argument("--grid", required=True, type=Path, help="CSV: time_s,latitude_deg,longitude_deg,cloud_fraction")
    ap.add_argument("--target", choices=("pre_pass", "lookahead"), default="pre_pass")
    ap.add_argument("--max-distance-km", type=float, default=12.0)   # team: cloud judged within 12 km of the target
    ap.add_argument("--max-age-s", type=float, default=600.0)   # team 2026-11-16: older than 10 min = unknown
    ap.add_argument("--output", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.output.exists():
        raise SystemExit("Choose a new output file")
    request = json.loads(a.request.read_text(encoding="utf-8"))
    with a.windows.open(encoding="utf-8", newline="") as f:
        windows = list(csv.DictReader(f))
    with a.grid.open(encoding="utf-8", newline="") as f:
        grid = list(csv.DictReader(f))
    values = window_cloud_from_grid(grid, request["mission"]["facilities"], windows,
                                    a.max_distance_km, a.max_age_s)
    request["parameters"][f"{a.target}_cloud_fraction"] = values
    a.output.write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"windows_updated": len(values), "parameter": f"{a.target}_cloud_fraction"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
