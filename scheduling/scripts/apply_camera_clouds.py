r"""Judge recent visible-camera frames with OmniCloudMask and write window cloud values into a request.

Each frame is an .npz file with:
  image      (3, H, W) Red, Green, NIR reflectance (a camera without NIR: NIR all zeros)
  gsd_m      pixel size [m]
  target_rc  (row, col) of the target in the image
  time_s     mission time the frame was taken
  facility_id

Example (Windows):
  python scripts\apply_camera_clouds.py --request my_request.json ^
      --windows examples\input\observation_windows.csv --frames camera_frames ^
      --model-dir models\omnicloudmask --target lookahead --output my_request_cloud.json

--fake uses a brightness threshold instead of the model, to try the flow without OmniCloudMask.
"""
import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import cloud_ai


def fake_predict(a):
    """Bright pixels (mean reflectance > 0.3) = thick cloud. For trying the flow only."""
    return (a.mean(axis=0, keepdims=True) > 0.3).astype(np.uint8) * cloud_ai.THICK


def judge_frames(folder, predict_fn=None, model_dir=None):
    frames = {}
    for path in sorted(Path(folder).glob("*.npz")):
        z = np.load(path)
        res = cloud_ai.judge(z["image"], float(z["gsd_m"]), tuple(int(x) for x in z["target_rc"]),
                             predict_fn=predict_fn, model_dir=model_dir)
        if res is not None:
            frames.setdefault(str(z["facility_id"]), []).append((float(z["time_s"]), res["cloud_fraction"]))
    return frames


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--request", required=True, type=Path)
    ap.add_argument("--windows", required=True, type=Path, help="observation_windows.csv")
    ap.add_argument("--frames", required=True, type=Path, help="folder of .npz camera frames")
    ap.add_argument("--target", choices=("pre_pass", "lookahead"), default="lookahead")
    ap.add_argument("--max-age-s", type=float, default=600.0)   # team 2026-11-16: older than 10 min = unknown
    ap.add_argument("--model-dir", help="stored OmniCloudMask weights")
    ap.add_argument("--fake", action="store_true", help="brightness threshold instead of the model")
    ap.add_argument("--output", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.output.exists():
        raise SystemExit("Choose a new output file")
    request = json.loads(a.request.read_text(encoding="utf-8"))
    with a.windows.open(encoding="utf-8", newline="") as f:
        windows = list(csv.DictReader(f))
    frames = judge_frames(a.frames, fake_predict if a.fake else None, a.model_dir)
    values = cloud_ai.window_cloud_from_frames(frames, windows, a.max_age_s)
    key = f"{a.target}_cloud_fraction"
    request["parameters"][key] = dict(request["parameters"].get(key, {}), **values)
    a.output.write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"frames": sum(len(v) for v in frames.values()), "windows_updated": len(values),
                      "parameter": key, "model": "fake" if a.fake else "omnicloudmask"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
