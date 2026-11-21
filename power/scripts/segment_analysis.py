"""Power by segment (궤도이탈 전력 구간별 계산, 2026-11-15) - run and save results.

  python scripts/segment_analysis.py --output outputs/segments_500km
  python scripts/segment_analysis.py --output outputs/segments_test --config config/segment_profile.json
  python scripts/segment_analysis.py --output outputs/segments_routes --config config/segment_profile_20261116.json \
      --routes ../adcs/outputs/landfill_ops_modes/summary.json      # 실제 루트(run_landfill_ops 결과)로 다시 계산

Writes:
  segment_table.csv          one row per segment (1~11) for every beta case
  worst_day_beta<B>.csv      24 h timeline (every 10 s)
  segments.json              everything above + safe mode, separation, sensitivity
  summary.md                 Korean summary table
"""
import argparse
import copy
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.segments import (route_stares, route_table, routes_from_landfill_ops, safe_mode, safe_mode_break_even_deg,
                          segment_table, separation, worst_day)

DEFAULT_CONFIG = ROOT/"config/segment_profile.json"
DATASHEET_SLEW_WH = 0.34      # docs/COMPONENT_SPEC_20261115.md, RW-0.06 datasheet scaled


def load_config(path=DEFAULT_CONFIG):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def analyse(cfg):
    result = {"tables": [], "worst_day": [], "timelines": {}}
    for beta in cfg["orbit"]["beta_cases_deg"]:
        result["tables"].append(segment_table(cfg, beta))
        stats, timeline = worst_day(cfg, beta, timeline_every_s=10)
        result["worst_day"].append(stats)
        result["timelines"][beta] = timeline
    result["safe_mode"] = {"nominal": safe_mode(cfg), "offset_60deg": safe_mode(cfg, 0.0, 60.0),
                           "break_even_offset_deg": safe_mode_break_even_deg(cfg)}
    result["separation"] = {"no_generation": separation(cfg),
                            "tumbling": separation(cfg, cfg["separation"]["tumbling_average_generation_w"])}
    # Sensitivity: slew energy from the component spec instead of the repo nominal 0.047 Wh.
    alt = copy.deepcopy(cfg)
    alt["events"]["slew_energy_wh"] = DATASHEET_SLEW_WH
    result["sensitivity_datasheet_slew"] = {
        "slew_energy_wh": DATASHEET_SLEW_WH,
        "inspection_rows": [next(r for r in segment_table(alt, b)["rows"] if r["segment"] == "4")
                            for b in cfg["orbit"]["beta_cases_deg"]],
        "worst_day": [worst_day(alt, b)[0] for b in cfg["orbit"]["beta_cases_deg"]]}
    # 2026-11-17: power by the routes the on-board planner actually flies (events.onboard_pass_routes)
    if cfg["events"].get("onboard_pass_routes"):
        rows = route_table(cfg)
        beta0 = min(cfg["orbit"]["beta_cases_deg"], key=abs)
        for r in rows:
            one = copy.deepcopy(cfg)
            for p in one["worst_day"]["day_passes"]:
                if p["mode"] == "onboard":
                    p["route"] = r["name"]
            s = worst_day(one, beta0)[0]
            r.update(beta_deg=beta0, min_soc=s["min_soc"], consumed_wh=s["consumed_wh"])
        result["routes"] = {"rows": rows, "worst_route_stares_s": route_stares(cfg)}
    return result


def _pct(x):
    return f"{x*100:+.1f}%"


def summary_markdown(res):
    lines = ["# 전력 구간별 계산 결과 (scripts/segment_analysis.py)", ""]
    for t in res["tables"]:
        lines += [f"## 베타각 {t['beta_deg']:g}° — 식 {t['eclipse_s']/60:.1f}분, 일조 {t['sunlit_s']/60:.1f}분",
                  f"정면 발전 {t['generation_full_w']:.1f} W, 추적 중 {t['tracking_w']:.1f} W, 촬영 중 {t['stare_w']:.1f} W", "",
                  "| 구간 | 시간(s) | 부하(W) | 발전(W) | 남는 전력(W) | 배터리(Wh) | 배터리 변화 |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for r in t["rows"]:
            lines.append(f"| {r['segment']} {r['name']} | {r['duration_s']:.0f} | {r['load_w']:.1f} | "
                         f"{r['generation_w']:.1f} | {r['net_w']:+.1f} | {r['battery_wh']:+.2f} | {_pct(r['soc_change'])} |")
        night = t["rows"][-1]
        dl = next(r for r in t["rows"] if r["segment"] == "8")
        lines += ["", f"- 식 전체(밤 다운링크 포함) 뒤 잔량: 95% → **{night['soc_after_from_full']*100:.1f}%**",
                  f"- 밤 다운링크 방전 전류 {dl['discharge_current_a']:.2f} A ({dl['c_rate']:.2f}C)", ""]
    lines += ["## 최악의 하루 (24시간 적분)", "", "| 베타각 | 최저 잔량 | 부족 전력(Wh) | 하루 소비(Wh) | 평균 부하(W) | 발전 가능(Wh) | 최대 부하(W) |",
              "|---:|---:|---:|---:|---:|---:|---:|"]
    for s in res["worst_day"]:
        lines.append(f"| {s['beta_deg']:g}° | {s['min_soc']*100:.1f}% | {s['shortfall_wh']:.1f} | {s['consumed_wh']:.0f} | "
                     f"{s['mean_load_w']:.1f} | {s['available_wh']:.0f} | {s['peak_load_w']:.1f} |")
    sm, sep = res["safe_mode"], res["separation"]
    lines += ["", "## 안전 모드·분리 직후", "",
              f"- 안전 모드 한 바퀴 순 변화 {_pct(sm['nominal']['net_soc_per_orbit'])}, 30→95% 회복 "
              f"{sm['nominal']['recovery_orbits']:.1f}바퀴 = **{sm['nominal']['recovery_hours']:.1f}시간**",
              f"- 태양에서 60° 어긋나면 회복 **{sm['offset_60deg']['recovery_hours']:.1f}시간**, "
              f"{sm['break_even_offset_deg']:.1f}° 넘게 어긋나면 회복되지 않음",
              f"- 분리 직후(발전 없음) 80→30%까지 **{sep['no_generation']['hours']:.2f}시간**, "
              f"패널 펼친 채 회전(평균 {sep['tumbling']['drain_wh_per_h']:.2f} Wh/h 방전) **{sep['tumbling']['hours']:.1f}시간**",
              "", "## 민감도: 휠 전환 에너지를 데이터시트 기준 0.34 Wh로 바꾸면", ""]
    for r, s in zip(res["sensitivity_datasheet_slew"]["inspection_rows"], res["sensitivity_datasheet_slew"]["worst_day"]):
        lines.append(f"- 베타각 {s['beta_deg']:g}°: 신속 관측 구간 부하 {r['load_w']:.1f} W, 배터리 {_pct(r['soc_change'])}, "
                     f"하루 최저 잔량 {s['min_soc']*100:.1f}%")
    if res.get("routes"):
        rows = res["routes"]["rows"]
        lines += ["", f"## 실제 루트별 촬영 전력 (베타각 {rows[0]['beta_deg']:g}°, 하루 촬영 통과 1번)", "",
                  "| 루트 | 정밀 | 신속 | 응시 합(s) | 탑재체+휠(Wh) | 촬영 구간 평균(W) | 하루 소비(Wh) | 하루 최저 잔량 |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for r in rows:
            lines.append(f"| {r['name']} {r['route']} | {r['quantification']} | {r['inspection']} | {r['stare_total_s']:g} | "
                         f"{r['energy_wh']:.3f} | {r['imaging_avg_w']:.2f} | {r['consumed_wh']:.1f} | {r['min_soc']*100:.1f}% |")
        lines += ["", f"- 위 '최악의 하루' 표는 에너지가 가장 큰 루트(응시 {res['routes']['worst_route_stares_s']})로 계산"]
    return "\n".join(lines) + "\n"


def write_outputs(res, out):
    out.mkdir(parents=True)
    with open(out/"segment_table.csv", "w", newline="", encoding="utf-8-sig") as fh:
        fields = ["beta_deg", "segment", "name", "duration_s", "load_w", "generation_w", "net_w", "consumed_wh",
                  "generated_wh", "battery_wh", "soc_change", "note"]
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for t in res["tables"]:
            for r in t["rows"]:
                w.writerow(dict(r, beta_deg=t["beta_deg"]))
    for beta, rows in res["timelines"].items():
        with open(out/f"worst_day_beta{beta:g}.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["time_s", "sunlit", "load_w", "generation_w", "soc", "events"])
            w.writeheader()
            w.writerows(rows)
    data = {k: v for k, v in res.items() if k != "timelines"}
    (out/"segments.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out/"summary.md").write_text(summary_markdown(res), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--routes", type=Path, default=None,
                    help="adcs run_landfill_ops 결과 summary.json: 그 실행에서 실제로 찍은 루트로 events.onboard_pass_routes를 바꿈")
    a = ap.parse_args(argv)
    out = a.output if a.output.is_absolute() else ROOT/a.output
    if out.exists():
        raise SystemExit(f"{out} already exists. Choose a new output folder.")
    cfg = load_config(a.config)
    if a.routes:
        cfg["events"]["onboard_pass_routes"] = routes_from_landfill_ops(json.loads(a.routes.read_text(encoding="utf-8")))
        cfg["events"]["onboard_pass_routes_basis"] = f"{a.routes} (run_landfill_ops)"
    res = analyse(cfg)
    write_outputs(res, out)
    print(summary_markdown(res))
    print(f"saved: {out}")


if __name__ == "__main__":
    main()
