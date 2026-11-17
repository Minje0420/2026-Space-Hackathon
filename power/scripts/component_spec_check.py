"""Power re-check for the component spec (2026-11-15: 500 km, tracking cap 1.1 deg/s).

  python scripts/component_spec_check.py --output outputs/component_spec_500km

Does the three power tasks in the spec:
 1. slew energy per target transition (15-20 s) from RW-0.06 datasheet peak power,
 2. ADCS average load 6.3-7.9 W vs the Table 11 8 W budget (GNSS move rule),
 3. battery/panel margin with 1-axis drive + yaw steering, drive stopped while staring.
The verify scenario uses the stored 500 km proposal ephemeris and places, on every
sunlit orbit, one 80 s quantification stare and three 5 s inspections with 18.2 s
slews. Each target sits at the sub-satellite point at mid-stare, i.e. a pass straight
overhead, which is the fastest body rotation (worst case for the frozen panel).
"""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import load_json
from src.adcs_load import adcs_load_summary, slew_energy_wh
from src.model import EARTH_RADIUS_M, Ephemeris, facility_gcrs, simulate, solar_vector
from src.season import eclipse_fraction, required_sunlit_generation_w

CASE = ROOT/"examples/proposal_cases/request_verify.json"
SLEW_S, SLEW_TORQUE, SLEW_MOMENTUM, SLEW_WH = 18.2, 0.028, 0.022, 0.047   # repo ADCS nominal case
SEQUENCE = (("quantification", 80.0), ("inspection", 5.0), ("inspection", 5.0), ("inspection", 5.0))


def _subpoint(r, epoch, t):
    probe = facility_gcrs(0.0, 0.0, epoch, t)          # longitude 0 at time t
    era = math.atan2(probe[1], probe[0])
    lon = math.degrees(math.atan2(r[1], r[0]) - era)
    lat = math.degrees(math.asin(r[2]/math.sqrt(sum(x*x for x in r))))
    return lat, (lon + 180) % 360 - 180


def build_case(min_sun_elev_deg=30.0):
    request = deepcopy(load_json(CASE))
    inputs = load_inputs(request, CASE)[1]
    mission = request["mission"]
    sat = mission["satellites"][0]["satellite_id"]
    duration = mission["duration_s"]
    ephem = Ephemeris([r for r in inputs["ephemeris"] if r["satellite_id"] == sat], duration, 1e9)
    epoch = mission["epoch_utc"]
    period = 5676.978028526
    facilities, windows, schedule, slews = [], [], [], []
    template = mission["facilities"][0]
    last = None
    for k in range(int(duration // period)):
        # first time this orbit with Sun elevation >= 30 deg below the satellite
        t = k*period
        while t < (k+1)*period - 400:
            r = ephem.position(t)
            s = solar_vector(epoch, t)
            rn, sn = math.sqrt(sum(x*x for x in r)), math.sqrt(sum(x*x for x in s))
            if sum(a*b for a, b in zip(r, s))/(rn*sn) > math.sin(math.radians(min_sun_elev_deg)) + 0.1:
                break
            t += 20
        else:
            continue
        prev = None
        for j, (mode, length) in enumerate(SEQUENCE):
            start = t if prev is None else prev["end_s"] + SLEW_S + 1e-6
            end = start + length
            if end >= duration:
                break
            lat, lon = _subpoint(ephem.position((start+end)/2), epoch, (start+end)/2)
            fid, wid = f"spec-site-{k:02d}-{j}", f"spec-window-{k:02d}-{j}"
            facilities.append(dict(template, facility_id=fid, name=f"overhead pass site {k}-{j}",
                                   latitude_deg=lat, longitude_deg=lon))
            windows.append({"window_id": wid, "satellite_id": sat, "facility_id": fid, "start_s": start,
                            "end_s": end, "off_nadir_max_deg": 30.0, "sun_elevation_min_deg": min_sun_elev_deg,
                            "cloud_fraction": 0.0})
            row = {"observation_id": f"spec-obs-{k:02d}-{j}", "satellite_id": sat, "facility_id": fid,
                   "window_id": wid, "start_s": start, "end_s": end, "mode": mode, "priority_score": 1.0}
            before = prev if prev is not None else last
            if before is not None:
                slews.append({"transition_id": f"{before['window_id']}->{wid}", "satellite_id": sat,
                              "from_window_id": before["window_id"], "to_window_id": wid,
                              "reference_time_s": before["end_s"], "duration_s": SLEW_S, "energy_wh": SLEW_WH,
                              "peak_torque_nm": SLEW_TORQUE, "peak_momentum_nms": SLEW_MOMENTUM})
            schedule.append(row)
            prev = last = row
    mission["facilities"] = facilities
    inputs.update(observation_windows=windows, observation_schedule=schedule, maneuver_estimates=slews)
    return request, inputs


def run_variant(request, inputs, pointing, maneuver):
    request = deepcopy(request)
    request["parameters"].update(pointing_power_loss_model=pointing, maneuver_energy_model=maneuver)
    out = simulate(request, inputs)
    d = next(iter(out["diagnostics"].values()))
    return {"pointing_power_loss_model": pointing, "maneuver_energy_model": maneuver,
            "generated_wh": d["generated_wh"], "pointing_loss_wh": d["pointing_loss_wh"],
            "maneuver_wh": d["maneuver_wh"], "imaging_wh": d["imaging_wh"], "peak_load_w": d["peak_load_w"],
            "minimum_soc_fraction": d["minimum_soc_fraction"],
            "feasible": out["outputs"]["power_assessment"]["feasible"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True, type=Path)
    a = ap.parse_args(argv)
    out = a.output if a.output.is_absolute() else ROOT/a.output
    if out.exists():
        raise SystemExit("Choose a new output folder")
    request, inputs = build_case()
    p = request["parameters"]
    adcs = adcs_load_summary(9.5)   # 팀 결정 2026-11-17: 자세제어 예산 9.5 W
    cases = ((15.0, 0.028), (SLEW_S, 0.028), (20.0, 0.020),
             (SLEW_S*math.sqrt(0.028/0.020), 0.020))    # last: repo slew re-timed to the 20 mN*m wheel
    slew = {m: {f"{d:.1f}s@{t*1000:g}mNm": slew_energy_wh(d, t, peak_momentum_nms=SLEW_MOMENTUM, model=m)
                for d, t in cases} for m in ("datasheet_scaled", "datasheet_peak")}
    variants = [run_variant(request, inputs, pt, me) for pt, me in (
        ("none", "adcs_estimate"), ("zenith_fixed_panel", "adcs_estimate"),
        ("single_axis_yaw_frozen_stare", "adcs_estimate"),
        ("single_axis_yaw_frozen_stare", "datasheet_scaled"),
        ("single_axis_yaw_frozen_stare", "datasheet_peak"))]
    # Orbit-average margin (worst season eclipse 37.8 % at 500 km, beta ~0).
    f = eclipse_fraction(500.0, 0.0)
    sunlit_w = (p["solar_constant_w_m2"]*p["panel_area_m2"]*p["panel_efficiency"]
                * p["panel_degradation_factor"]*p["power_conversion_efficiency"])
    frozen = variants[2]
    ideal = variants[0]
    frozen_factor = frozen["generated_wh"]/ideal["generated_wh"]
    load_w = 8 + adcs["adcs_budget_w_used"] + adcs["extra_bus_load_w"] + 1.5 + 2 + 2.5 + 3   # Table 11
    peak_slews_per_day = len(inputs["maneuver_estimates"])
    slew_avg_w = {m: variants[k]["maneuver_wh"]/24.0 for k, m in ((2, "adcs_estimate"), (3, "datasheet_scaled"),
                                                                  (4, "datasheet_peak"))}
    need = {m: required_sunlit_generation_w(load_w + w, f, p["charge_efficiency"], p["discharge_efficiency"], 1.0)
            for m, w in slew_avg_w.items()}
    margin = {"eclipse_fraction_worst": f, "sunlit_generation_w_ideal": sunlit_w,
              "frozen_stare_generation_factor": frozen_factor,
              "orbit_average_load_w_table11": load_w, "slew_average_w": slew_avg_w,
              "required_sunlit_w_margin1": need,
              "worst_case_margin": {m: sunlit_w*frozen_factor/n for m, n in need.items()},
              "proposal_2x_rule_met": {m: sunlit_w*frozen_factor >= 2*n for m, n in need.items()}}
    report = {"spec": "궤도이탈 정밀 위성 부품 요구 스펙 (2026-11-15) 500 km, 1.1 deg/s",
              "scenario": f"{len(inputs['observation_schedule'])} stares, {peak_slews_per_day} slews in 24 h; "
                          "overhead passes (worst body rate)",
              "adcs_load": adcs, "slew_energy_wh_per_transition": slew,
              "repo_nominal_slew_wh": SLEW_WH, "verify_variants": variants, "margin": margin}
    out.mkdir(parents=True)
    (out/"component_spec_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
