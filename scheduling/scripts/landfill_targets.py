"""Landfill target table -> scheduling request pieces, and ground updates after a pass.

  python scripts/landfill_targets.py --output outputs/landfill_uplink.json
  python scripts/landfill_targets.py --table outputs/landfill_uplink.json --report pass_report.json \
         --output outputs/landfill_uplink_next.json --now-s 13300
  python scripts/landfill_targets.py --repair lf-sudokwon --output outputs/after_repair.json

Writes {"epoch_utc", "facilities": [...mission facilities...], "facility_priorities": {...},
"ranking": [...]} so that a request can use priority_model = expected_detectable_emission.

Pass report format (from the on-board scheduler's pass_report, one row per target looked at):
  [{"facility_id": "lf-busan-saenggok", "time_s": 13100, "detected_kg_h": 950},   # leak seen
   {"facility_id": "lf-daejeon-geumgo", "time_s": 13140, "detected_kg_h": null}]  # clean look
Targets that were skipped need no row: their A term keeps growing, which raises them next time.

Cloud rule (2026-11-16): a row may carry "cloud_fraction" (OmniCloudMask on the downlinked visible
frame, src/cloud_ai.py) or "camera_npy" + "gsd_m" + "target_rc" so the script judges it itself.
A look above --max-cloud (default 0.5) is cloud-covered: the SWIR scene says nothing about the leak,
so it is kept only as "cloudy_looks_s" and does NOT count as a clean look (P and A stay as they were).
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import cloud_ai
from src import priority as edm

TARGETS = ROOT/"config/landfill_targets.json"
EPOCH = "2026-11-16T00:00:00Z"


def _t(iso_date, epoch_utc):
    epoch = datetime.fromisoformat(epoch_utc.replace("Z", "+00:00"))
    day = datetime.fromisoformat(iso_date).replace(tzinfo=timezone.utc)
    return (day - epoch).total_seconds()


def build(targets=None, epoch_utc=EPOCH):
    targets = targets or json.loads(TARGETS.read_text(encoding="utf-8"))["targets"]
    facilities, priorities = [], {}
    for t in targets:
        facilities.append({"facility_id": t["facility_id"], "name": t["name"],
                           "latitude_deg": t["latitude_deg"], "longitude_deg": t["longitude_deg"], "altitude_m": 0})
        dets = [[_t(d["date"], epoch_utc), float(d["kg_per_h"])] for d in t["detections"]]
        # Public records list detection days only, so looks = detections until our satellite adds clean looks.
        priorities[t["facility_id"]] = {"detections": dets, "observations_s": [d[0] for d in dets]}
    return {"epoch_utc": epoch_utc, "facilities": facilities, "facility_priorities": priorities}


def row_cloud_fraction(row, predict_fn=None, model_dir=None):
    """cloud_fraction given in the row, else judged from its camera frame, else None (no camera)."""
    if row.get("cloud_fraction") is not None:
        return float(row["cloud_fraction"])
    if row.get("camera_npy"):
        import numpy as np
        img = np.load(row["camera_npy"])
        res = cloud_ai.judge(img, float(row["gsd_m"]), tuple(row["target_rc"]), predict_fn=predict_fn,
                             model_dir=model_dir)
        return None if res is None else res["cloud_fraction"]
    return None


def apply_report(table, report, max_cloud=cloud_ai.DEFAULT_MAX_CLOUD, predict_fn=None, model_dir=None):
    pri = dict(table["facility_priorities"])
    for row in report:
        fid = row["facility_id"]
        if fid not in pri:
            raise ValueError(f"unknown facility in report: {fid}")
        cf = row_cloud_fraction(row, predict_fn, model_dir)
        if not cloud_ai.look_counts(cf, max_cloud):
            if row.get("detected_kg_h") is not None:
                raise ValueError(f"{fid}: a detection was reported on a cloud-covered look ({cf:.2f})")
            data = dict(pri[fid])
            data["cloudy_looks_s"] = list(data.get("cloudy_looks_s", [])) + [float(row["time_s"])]
            pri[fid] = data
            continue
        pri[fid] = edm.record_look(pri[fid], row["time_s"], row.get("detected_kg_h"))
    return dict(table, facility_priorities=pri)


def mark_repair(table, facility_ids):
    pri = dict(table["facility_priorities"])
    for fid in facility_ids:
        if fid not in pri:
            raise ValueError(f"unknown facility: {fid}")
        pri[fid] = dict(pri[fid], repair_pending=True)
    return dict(table, facility_priorities=pri)


def ranking(table, now_s=0.0, settings=None):
    cfg = edm.settings(settings, len(table["facilities"]))
    names = {f["facility_id"]: f["name"] for f in table["facilities"]}
    rows = []
    for fid, data in table["facility_priorities"].items():
        q, p, a = edm.terms(data, now_s, cfg)
        s, _ = edm.score(data, now_s, cfg)
        steady = q * min(1.0, q / cfg["detect_limit_nadir_kg_h"]) * p      # A = 1
        mode, why = edm.observation_mode(data, now_s, cfg)
        rows.append({"facility_id": fid, "name": names[fid], "mode": mode, "mode_reason": why,
                     "stare_s": 40 if mode == "quantification" else 1, "Q_kg_h": round(q, 1), "P": round(p, 3),
                     "A": round(a, 3), "score_kg_h": round(s, 1), "score_A1_kg_h": round(steady, 1)})
    # Team decision 2026-11-16: quantification targets (40 s) come before inspection targets (1 s, one photo).
    return sorted(rows, key=lambda r: (r["mode"] != "quantification", -r["score_kg_h"], -r["score_A1_kg_h"],
                                       r["facility_id"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--table", type=Path, help="previous output to update (default: build from config)")
    ap.add_argument("--epoch-utc", default=EPOCH)
    ap.add_argument("--report", type=Path, help="pass report JSON list")
    ap.add_argument("--repair", nargs="*", default=[], help="facility ids whose repair was reported")
    ap.add_argument("--now-s", type=float, default=0.0, help="mission time for the ranking")
    ap.add_argument("--max-cloud", type=float, default=cloud_ai.DEFAULT_MAX_CLOUD,
                    help="cloud fraction above which a look does not count (default 0.5)")
    ap.add_argument("--model-dir", help="stored OmniCloudMask weights, for rows that give camera_npy")
    a = ap.parse_args(argv)
    table = json.loads(a.table.read_text(encoding="utf-8")) if a.table else build(epoch_utc=a.epoch_utc)
    table.pop("ranking", None)
    if a.report:
        table = apply_report(table, json.loads(a.report.read_text(encoding="utf-8")), a.max_cloud,
                             model_dir=a.model_dir)
    if a.repair:
        table = mark_repair(table, a.repair)
    table["ranking"] = ranking(table, a.now_s)
    out = a.output if a.output.is_absolute() else ROOT/a.output
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for r in table["ranking"]:
        print(f"{r['score_kg_h']:8.1f}  (A=1: {r['score_A1_kg_h']:6.1f})  {r['name']}")
    print(f"saved: {out}")


if __name__ == "__main__":
    main()
