"""Physical checks of large-eddy simulation runs before any sequence is cut from them.

  python scripts/les_check.py --runs-dir <runs> [--methanet LES_original_MethaNet.h5]

Per run: mass crossing lines downwind of the source divided by the emission rate (must be 1 within 15 %),
share of mass upwind of the source (must be under 1 %), drift of total mass over the stored period (under 25 %).
With --methanet, the residence time within 500 m of the source is compared, per wind forcing, with the public
MethaNet large-eddy simulation images (Zenodo 10.5281/zenodo.22775616; 20.3 kg/h, 5 m cells). That comparison
is reported, not gated: the two simulations differ in set-up, so only a gross mismatch (factor 2) is flagged.
Output: <runs>/les_check.json. Exit code 1 when a run fails.
"""
from __future__ import annotations

import argparse
import json
import sys
import hashlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.les import RUN_ACCEPTANCE_SCHEMA, check_run, file_sha, load_runs, residence_time_s, run_binding  # noqa: E402

METHANET_Q_KGPS = 20.3 / 3600.0
METHANET_MD5 = "337c60ebdfbe0577c85f5acbcd9f4082"
REFERENCE_MEDIAN_S = [679, 342, 269, 216, 179, 156, 140, 129, 120, 112]


def atomic_json(path, value):
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=".les_check_", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, sort_keys=True, indent=1, allow_nan=False)
            fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if Path(tmp).exists():
            Path(tmp).unlink()


def methanet_reference(path, scenes: int = 200):
    """Residence time within 500 m of the source for each wind forcing of the MethaNet file."""
    import h5py
    out = {}
    with h5py.File(path, "r") as f:
        winds = f["wind_speed_forcing"][:]
        if list(map(float, winds)) != list(map(float, range(1, 11))):
            raise ValueError("unexpected MethaNet wind coordinates")
        for w, u in enumerate(winds):
            x = f["images"][w, :scenes].astype(np.float32)
            mean = x.mean(0)
            iy, ix = np.unravel_index(int(np.argmax(mean)), mean.shape)  # the source is the peak of the mean image
            tau = [residence_time_s(a, (ix, iy), 5.0, 500.0, METHANET_Q_KGPS) for a in x]
            out[float(u)] = {"median_s": float(np.median(tau)), "p10_s": float(np.percentile(tau, 10)), "p90_s": float(np.percentile(tau, 90))}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--methanet")
    ap.add_argument("--allow-test-fixtures", action="store_true", help="unit fixtures only; outputs are ineligible for production")
    args = ap.parse_args()
    runs = load_runs(args.runs_dir)
    if not runs:
        raise SystemExit("no runs found")
    if not args.allow_test_fixtures and not args.methanet:
        raise SystemExit("production acceptance requires the verified MethaNet H5 comparison")
    ref_binding = None
    if args.methanet:
        h = hashlib.md5()
        with open(args.methanet, "rb") as fh:
            for block in iter(lambda: fh.read(8 * 1024 * 1024), b""):
                h.update(block)
        if h.hexdigest() != METHANET_MD5:
            raise SystemExit("MethaNet reference MD5 mismatch; do not refresh expected hash")
        ref_binding = {"md5": h.hexdigest(), "sha256": file_sha(args.methanet)}
    ref = methanet_reference(args.methanet) if args.methanet else None
    checker = {"src/plume_wind/les.py": file_sha(ROOT / "src/plume_wind/les.py"),
               "scripts/les_check.py": file_sha(Path(__file__))}
    rows = []
    for r in runs:
        binding = run_binding(r, test_only=args.allow_test_fixtures)
        c = check_run(r)
        c.update(schema=RUN_ACCEPTANCE_SCHEMA, run_binding=binding,
                 checker_files=checker, test_only=binding["test_only"], methanet_binding=ref_binding)
        if ref and c["residence_time_500m_s"]:
            u = min(ref, key=lambda k: abs(k - c["wind_forcing_mps"]))
            c["methanet_wind_mps"] = u
            c["methanet_residence_time_500m_s"] = ref[u]
            c["residence_ratio_to_methanet"] = c["residence_time_500m_s"] / ref[u]["median_s"]
            c["methanet_gross_mismatch"] = bool(abs(u - c["wind_forcing_mps"]) <= 0.5 and not 0.5 <= c["residence_ratio_to_methanet"] <= 2.0)
            if c["methanet_gross_mismatch"] and not str(r.info.get("methanet_mismatch_explanation", "")).strip():
                c["pass"] = False
                c["acceptance_error"] = "factor-two MethaNet mismatch requires a recorded physical explanation"
        atomic_json(r.path / "les_check.json", c)
        rows.append(c)
        print(json.dumps(c))
    roles = {}
    for c in rows:
        roles.setdefault(c["role"], []).append(c["run_id"])
    out = {"schema": RUN_ACCEPTANCE_SCHEMA, "runs": rows, "runs_by_role": roles, "methanet_reference": ref,
           "methanet_binding": ref_binding, "reference_goal_medians_s": REFERENCE_MEDIAN_S,
           "all_pass": all(c["pass"] for c in rows)}
    atomic_json(Path(args.runs_dir, "les_check.json"), out)
    print("all pass:", out["all_pass"], "| runs by role:", {k: len(v) for k, v in roles.items()})
    sys.exit(0 if out["all_pass"] else 1)


if __name__ == "__main__":
    main()
