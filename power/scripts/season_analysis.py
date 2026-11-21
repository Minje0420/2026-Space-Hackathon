"""Run the yearly beta-angle / eclipse / panel-sizing analysis for the proposal orbit.

  python scripts/season_analysis.py --output outputs/season_500km
"""
import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.season import season_table, required_sunlit_generation_w


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--epoch-utc", default="2026-01-01T00:00:00Z")
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--altitude-km", type=float, default=500.0)   # 제안서 표 4
    ap.add_argument("--inclination-deg", type=float, default=40.0)
    ap.add_argument("--raan-deg", type=float, nargs="+", default=[0.0, 120.0, 240.0])
    ap.add_argument("--orbit-average-load-w", type=float, default=26.5)   # 제안서 표 11, 자세제어 9.5 W (2026-11-17 팀 결정, 원래 25 W)
    ap.add_argument("--margin", type=float, default=2.0)                  # 제안서 24쪽 "약 2배 여유"
    ap.add_argument("--parameters", type=Path, default=ROOT/"config/model_parameters.json")
    a = ap.parse_args(argv)
    out = a.output if a.output.is_absolute() else ROOT/a.output
    if out.exists():
        raise SystemExit("Choose a new output folder")
    out.mkdir(parents=True)
    p = json.loads(a.parameters.read_text(encoding="utf-8"))
    eta_c, eta_d = p["charge_efficiency"], p["discharge_efficiency"]
    w_per_m2 = (p["solar_constant_w_m2"]*p["panel_efficiency"]*p["panel_degradation_factor"]
                *p["power_conversion_efficiency"])
    available = w_per_m2*p["panel_area_m2"]
    summary = {"orbit": {"altitude_km": a.altitude_km, "inclination_deg": a.inclination_deg,
                         "raan_deg": a.raan_deg, "epoch_utc": a.epoch_utc, "days": a.days},
               "assumptions": "J2 nodal regression, low-order Sun, cylindrical shadow, ideal Sun tracking for the "
                              "orbit-average generation; panel numbers from the power configuration (assumed values).",
               "configured_sunlit_generation_w": available, "satellites": {}}
    for k, raan in enumerate(a.raan_deg):
        rows = season_table(a.epoch_utc, a.days, a.altitude_km, a.inclination_deg, raan)
        for r in rows:
            r["orbit_average_generation_w"] = available*(1-r["eclipse_fraction"])
            r["required_sunlit_generation_w"] = required_sunlit_generation_w(
                a.orbit_average_load_w, r["eclipse_fraction"], eta_c, eta_d, a.margin)
            r["meets_margin"] = available >= r["required_sunlit_generation_w"]
        name = f"plane-{k+1}-raan{raan:g}"
        with (out/f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)
        worst = max(rows, key=lambda r: r["eclipse_fraction"])
        need = worst["required_sunlit_generation_w"]
        summary["satellites"][name] = {
            "beta_min_deg": min(r["beta_deg"] for r in rows), "beta_max_deg": max(r["beta_deg"] for r in rows),
            "eclipse_fraction_max": worst["eclipse_fraction"], "worst_date": worst["date"],
            "full_sun_days": sum(r["eclipse_fraction"] == 0 for r in rows),
            "required_sunlit_generation_w_worst": need,
            "required_panel_area_m2_worst": need/w_per_m2,
            "days_meeting_margin": sum(r["meets_margin"] for r in rows),
            "low_generation_dates": [r["date"] for r in rows if not r["meets_margin"]][:400]}
    (out/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({k: {x: v[x] for x in ("beta_min_deg", "beta_max_deg", "eclipse_fraction_max",
                                             "required_sunlit_generation_w_worst", "required_panel_area_m2_worst",
                                             "days_meeting_margin")}
                      for k, v in summary["satellites"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
