"""OmniCloudMask cloud judgement on the ground (2026-11-16): helpers, cloud rule in the score update, scripts.

The real model is not installed in the test environment, so a fake predictor with the same
input/output format ((3,H,W) -> (1,H,W) classes 0-3) stands in for omnicloudmask.predict_from_array.
"""
import csv
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

try:
    import numpy as np
except ImportError:          # numpy is optional for the scheduling module
    np = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import cloud_ai
from src import priority as edm


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT/rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lt = load("landfill_targets_cloud", "scripts/landfill_targets.py")
acc = load("apply_camera_clouds", "scripts/apply_camera_clouds.py") if np is not None else None
needs_numpy = unittest.skipIf(np is None, "numpy not installed (optional for scheduling)")


def half_cloud(a):
    m = np.zeros((1,) + a.shape[1:], dtype=np.uint8)
    m[0, :, : a.shape[2] // 2] = cloud_ai.THICK
    m[0, :2, a.shape[2] // 2:] = cloud_ai.SHADOW
    return m


@needs_numpy
class HelperTests(unittest.TestCase):
    def test_nir_zero_when_missing(self):
        x = cloud_ai.to_ocm_input(np.ones((3, 4)), np.ones((3, 4)))
        self.assertEqual((3, 3, 4), x.shape)
        self.assertEqual(0.0, float(x[2].max()))
        with self.assertRaises(ValueError):
            cloud_ai.to_ocm_input(np.ones((3, 4)), np.ones((4, 3)))

    def test_downsample_and_roi(self):
        img = np.arange(2 * 10 * 10, dtype=np.float32).reshape(2, 10, 10)
        small, gsd = cloud_ai.downsample(img, 10.0, 50.0)
        self.assertEqual((2, 2, 2), small.shape)
        self.assertEqual(50.0, gsd)
        self.assertAlmostEqual(float(img[0, :5, :5].mean()), float(small[0, 0, 0]))
        same, g2 = cloud_ai.downsample(img, 50.0, 50.0)
        self.assertEqual(img.shape, same.shape)
        self.assertEqual(50.0, g2)

    def test_judge_fraction_and_shadow_option(self):
        img = np.ones((3, 1200, 1200), dtype=np.float32)
        f = cloud_ai.judge(img, 10.0, (600, 600), predict_fn=half_cloud)
        self.assertAlmostEqual(0.5, f["cloud_fraction"], delta=0.01)
        self.assertEqual(50.0, f["judge_gsd_m"])
        g = cloud_ai.judge(img, 10.0, (600, 600), predict_fn=half_cloud, count_shadow=True)
        self.assertGreater(g["cloud_fraction"], f["cloud_fraction"])
        with self.assertRaises(ValueError):
            cloud_ai.judge(np.ones((2, 10, 10)), 10.0, (5, 5), predict_fn=half_cloud)

    def test_missing_package_message(self):
        try:
            import omnicloudmask  # noqa: F401
        except ImportError:
            with self.assertRaisesRegex(RuntimeError, "pip install omnicloudmask"):
                cloud_ai.ocm_predictor()

    def test_window_values_respect_ten_minutes(self):
        frames = {"f1": [(1000.0, 0.8), (1500.0, 0.2)]}
        wins = [{"window_id": "w1", "facility_id": "f1", "start_s": "1600"},
                {"window_id": "w2", "facility_id": "f1", "start_s": "2200"},
                {"window_id": "w3", "facility_id": "f1", "start_s": "1400"},
                {"window_id": "w4", "facility_id": "f2", "start_s": "1600"}]
        self.assertEqual({"w1": 0.2, "w3": 0.8}, cloud_ai.window_cloud_from_frames(frames, wins))


class CloudRuleInScoreTests(unittest.TestCase):
    """A cloud-covered look says nothing about the leak, so it must not lower P or reset A."""

    def setUp(self):
        self.table = lt.build()
        self.fid = "lf-gwangju"

    def p_and_a(self, table, now_s):
        cfg = edm.settings(None, len(table["facilities"]))
        q, p, a = edm.terms(table["facility_priorities"][self.fid], now_s, cfg)
        return p, a

    def test_clean_look_lowers_p_cloudy_look_does_not(self):
        p0, a0 = self.p_and_a(self.table, 1000.0)
        clean = lt.apply_report(self.table, [{"facility_id": self.fid, "time_s": 900.0, "cloud_fraction": 0.1}])
        cloudy = lt.apply_report(self.table, [{"facility_id": self.fid, "time_s": 900.0, "cloud_fraction": 0.9}])
        p1, a1 = self.p_and_a(clean, 1000.0)
        p2, a2 = self.p_and_a(cloudy, 1000.0)
        self.assertLess(p1, p0)
        self.assertLess(a1, a0)
        self.assertAlmostEqual(p0, p2)
        self.assertAlmostEqual(a0, a2)
        self.assertEqual([900.0], cloudy["facility_priorities"][self.fid]["cloudy_looks_s"])

    def test_no_camera_value_counts_as_before(self):
        a = lt.apply_report(self.table, [{"facility_id": self.fid, "time_s": 900.0}])
        b = lt.apply_report(self.table, [{"facility_id": self.fid, "time_s": 900.0, "cloud_fraction": 0.5}])
        self.assertEqual(a["facility_priorities"][self.fid], b["facility_priorities"][self.fid])

    def test_detection_on_cloudy_look_is_rejected(self):
        with self.assertRaises(ValueError):
            lt.apply_report(self.table, [{"facility_id": self.fid, "time_s": 900.0, "cloud_fraction": 0.9,
                                          "detected_kg_h": 500.0}])

    @needs_numpy
    def test_camera_frame_judged_in_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            npy = Path(tmp) / "frame.npy"
            np.save(npy, np.ones((3, 1200, 1200), dtype=np.float32))
            row = {"facility_id": self.fid, "time_s": 900.0, "camera_npy": str(npy), "gsd_m": 10.0,
                   "target_rc": [600, 600]}
            cloudy = lt.apply_report(self.table, [row], max_cloud=0.4, predict_fn=half_cloud)
            self.assertIn("cloudy_looks_s", cloudy["facility_priorities"][self.fid])
            ok = lt.apply_report(self.table, [row], max_cloud=0.6, predict_fn=half_cloud)
            self.assertNotIn("cloudy_looks_s", ok["facility_priorities"][self.fid])

    def test_bad_cloudy_field_rejected(self):
        with self.assertRaises(ValueError):
            edm._check({"cloudy_looks_s": ["x"]})


@needs_numpy
class ApplyCameraScriptTests(unittest.TestCase):
    def test_fake_flow_writes_lookahead(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "frames").mkdir()
            img = np.zeros((3, 240, 240), dtype=np.float32)
            img[:, :, :120] = 0.6                                        # bright half = cloud for the fake
            np.savez(tmp / "frames" / "a.npz", image=img, gsd_m=50.0, target_rc=[120, 120], time_s=1000.0,
                     facility_id="lf-gwangju")
            with open(tmp / "w.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["window_id", "facility_id", "start_s"])
                w.writeheader()
                w.writerow({"window_id": "w1", "facility_id": "lf-gwangju", "start_s": 1200})
            (tmp / "r.json").write_text(json.dumps({"parameters": {}}), encoding="utf-8")
            acc.main(["--request", str(tmp / "r.json"), "--windows", str(tmp / "w.csv"), "--frames",
                      str(tmp / "frames"), "--fake", "--output", str(tmp / "out.json")])
            out = json.loads((tmp / "out.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(0.5, out["parameters"]["lookahead_cloud_fraction"]["w1"], delta=0.02)
            with self.assertRaises(SystemExit):
                acc.main(["--request", str(tmp / "r.json"), "--windows", str(tmp / "w.csv"), "--frames",
                          str(tmp / "frames"), "--fake", "--output", str(tmp / "out.json")])


if __name__ == "__main__":
    unittest.main()
