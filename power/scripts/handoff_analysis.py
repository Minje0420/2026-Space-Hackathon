"""Power side of the scheduling -> power handoff (2026-11-16): generation, SOC, current, daily balance.

  python scripts/handoff_analysis.py --output outputs/handoff_20261116
  python scripts/handoff_analysis.py --output outputs/handoff_eclipse --ephemeris <orbit>/ephemeris.csv

What it does (the four "전력 담당이 할 일" items of the handoff document):
 1. generation every second from sun_body and the panel model (1-axis +Y drive, normal -Z at 0 deg,
    85.8 W, yaw steering in standby only when |beta| > 20 deg), with the drive frozen during stares
    and, for comparison, tracking throughout;
 2. SOC through each pass from SOC 0.85 (normal) and 0.47 (the scheduler's "skip the pass" case),
    maximum battery discharge/charge current at 28 V;
 3. a daily balance with one imaging pass a day (November) and three (summer) for beta 0/20/54.4/63.4 deg
    using config/segment_profile_20261116.json;
 4. pass loads for power.verify: config/model_parameters.json pass_auxiliary_loads (FOG, cooling).
Without --ephemeris every row is taken as sunlit (all six handoff passes are daytime passes; the
7-day orbit output confirms no eclipse inside them).
"""
import argparse
import copy
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.handoff import ephemeris_sunlit, read_timeline, simulate
from src.model import solar_vector
from src.season import beta_deg, nodal_rate_rad_s
from src.segments import worst_day

DEFAULT_INPUT = ROOT/"examples/handoff_20261116"
PROFILE = ROOT/"config/segment_profile_20261116.json"
EPOCH = "2026-11-16T00:00:00Z"
RAAN_DEG = {"sat-A": 0.0, "sat-B": 120.0, "sat-C": 240.0}       # config/mission.json


def pass_beta(sat, t_s, epoch=EPOCH, altitude_km=500.0, inclination_deg=40.0):
    import math
    raan = math.radians(RAAN_DEG[sat]) + nodal_rate_rad_s(altitude_km, inclination_deg)*t_s
    return beta_deg(raan, inclination_deg, solar_vector(epoch, t_s))


def analyse(input_dir=DEFAULT_INPUT, ephemeris=None, epoch=EPOCH, full_w=85.8):
    files = sorted(Path(input_dir).glob("power_timeline_*.csv"), key=lambda p: float(p.stem.split("_")[-1]))
    if not files:
        raise SystemExit(f"no power_timeline_*.csv in {input_dir}")
    sunlit_by_sat = {}
    if ephemeris:
        rows = list(csv.DictReader(open(ephemeris, newline="", encoding="utf-8")))
        for sat in {r["satellite_id"] for r in rows}:
            sunlit_by_sat[sat] = ephemeris_sunlit([r for r in rows if r["satellite_id"] == sat], epoch)
    passes, traces = [], {}
    for f in files:
        sat = f.stem.split("_")[2]
        rows = read_timeline(f)
        beta = pass_beta(sat, rows[0]["t_s"], epoch)
        entry = {"pass": f.stem.replace("power_timeline_", ""), "satellite_id": sat, "start_s": rows[0]["t_s"],
                 "duration_s": rows[-1]["t_s"]-rows[0]["t_s"]+1, "beta_deg": round(beta, 2)}
        for policy in ("frozen_during_stare", "tracking"):
            for soc0 in (0.85, 0.47):
                out, trace = simulate(rows, full_w=full_w, beta_deg=beta, policy=policy, soc0=soc0,
                                      sunlit=sunlit_by_sat.get(sat))
                entry[f"{policy}@{soc0:g}"] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}
                if policy == "frozen_during_stare" and soc0 == 0.85:
                    traces[entry["pass"]] = trace
        passes.append(entry)
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    daily = []
    for label, day_passes in (("november_1_pass", profile["worst_day"]["day_passes"]),
                              ("summer_3_passes", [{"orbit": k, "mode": "onboard"} for k in (1, 2, 3)])):
        cfg = copy.deepcopy(profile)
        cfg["worst_day"]["day_passes"] = day_passes
        for b in profile["orbit"]["beta_cases_deg"]:
            s, _ = worst_day(cfg, b)
            daily.append({"case": label, "beta_deg": b, "min_soc": round(s["min_soc"], 4),
                          "shortfall_wh": round(s["shortfall_wh"], 3), "consumed_wh": round(s["consumed_wh"], 1),
                          "available_wh": round(s["available_wh"], 1), "mean_load_w": round(s["mean_load_w"], 2),
                          "margin_available_over_consumed": round(s["available_wh"]/s["consumed_wh"], 2)})
    return {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "input": str(input_dir), "eclipse_check": bool(ephemeris), "full_generation_w": full_w,
            "passes": passes, "daily": daily}, traces


def summary_markdown(res):
    L = ["# 넘김 자료 전력 확인 (power/scripts/handoff_analysis.py)", "",
         f"정면 발전 {res['full_generation_w']} W, 그림자 확인: {'궤도력으로 확인' if res['eclipse_check'] else '모두 일조로 가정'}", "",
         "## 통과별 (촬영 중 구동 정지, 시작 SOC 0.85)", "",
         "| 통과 | β (°) | 부하 Wh | 발전 Wh | 이상 발전 Wh | 표적 지향 중 평균 입사 | 끝 SOC | 최대 방전 A (C) | 구동 계속 시 발전 Wh |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for p in res["passes"]:
        f, t = p["frozen_during_stare@0.85"], p["tracking@0.85"]
        L.append(f"| {p['pass']} | {p['beta_deg']} | {f['load_wh']:.2f} | {f['generated_wh']:.2f} | {f['ideal_wh']:.2f} | "
                 f"{f['sim_incidence_mean']:.3f} | {f['end_soc']:.3f} | {f['max_discharge_a']:.2f} ({f['max_discharge_c']:.2f}C) | "
                 f"{t['generated_wh']:.2f} |")
    low = [p["frozen_during_stare@0.47"] for p in res["passes"]]
    L += ["", f"시작 SOC 0.47에서도 통과 중 최저 SOC {min(x['min_soc'] for x in low):.3f}, 부족 전력 "
          f"{sum(x['shortfall_wh'] for x in low):.2f} Wh", "",
          "## 하루 수지 (config/segment_profile_20261116.json)", "",
          "| 경우 | β (°) | 최저 SOC | 부족 Wh | 소비 Wh | 발전 가능 Wh | 발전/소비 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for d in res["daily"]:
        L.append(f"| {d['case']} | {d['beta_deg']:g} | {d['min_soc']*100:.1f}% | {d['shortfall_wh']:.1f} | {d['consumed_wh']:.0f} | "
                 f"{d['available_wh']:.0f} | {d['margin_available_over_consumed']:.2f} |")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    ap.add_argument("--ephemeris", type=Path, help="orbit ephemeris.csv (GCRS) for an eclipse check")
    ap.add_argument("--epoch-utc", default=EPOCH)
    ap.add_argument("--full-generation-w", type=float, default=85.8)
    a = ap.parse_args(argv)
    out = a.output if a.output.is_absolute() else ROOT/a.output
    if out.exists():
        raise SystemExit(f"{out} already exists. Choose a new output folder.")
    res, traces = analyse(a.input, a.ephemeris, a.epoch_utc, a.full_generation_w)
    out.mkdir(parents=True)
    (out/"handoff_power.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    (out/"summary.md").write_text(summary_markdown(res), encoding="utf-8")
    for name, trace in traces.items():
        with open(out/f"soc_{name}.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(trace[0]))
            w.writeheader()
            w.writerows(trace)
    print(summary_markdown(res))
    print(f"saved: {out}")


if __name__ == "__main__":
    main()
