import json
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import Config
from src.qualification import tracking_rate_limit, wheel_rate_capacity_rad_s

CASE = Path(__file__).resolve().parents[1]/"validation"/"basilisk"/"cases"/"v4_650km"/"adcs_request.json"


def load():
    request = json.loads(CASE.read_text(encoding="utf-8"))
    return request["mission"], dict(request["parameters"])


class RateCriterionTests(unittest.TestCase):
    def test_default_is_historical_mission_target(self):
        mission, p = load()
        limit, basis = tracking_rate_limit(Config.from_parameters(p), mission, p)
        self.assertAlmostEqual(limit, np.deg2rad(.8))
        self.assertEqual(basis["criterion"], "mission_target")

    def test_hardware_capability_is_min_of_wheels_and_tracker(self):
        mission, p = load()
        p["tracking_rate_criterion"] = "hardware_capability"
        c = Config.from_parameters(p)
        limit, basis = tracking_rate_limit(c, mission, p)
        self.assertAlmostEqual(limit, min(basis["wheel_rate_capacity_rad_s"], np.deg2rad(3)))
        self.assertAlmostEqual(basis["mission_expected_rate_rad_s"], np.deg2rad(.8))
        p["star_tracker_max_rate_deg_s"] = 100
        c = Config.from_parameters(p)
        limit, basis = tracking_rate_limit(c, mission, p)
        self.assertEqual(basis["binding"], "wheel")

    def test_wheel_capacity_scales_with_momentum_limit_and_drops_with_failed_wheel(self):
        _, p = load()
        full, _ = wheel_rate_capacity_rad_s(Config.from_parameters(p), 300)
        q = dict(p); q["wheel_momentum_limit_nms"] = .2
        half, _ = wheel_rate_capacity_rad_s(Config.from_parameters(q), 300)
        self.assertAlmostEqual(half/full, .5, places=6)
        r = dict(p); r["wheel_axes_body"] = p["wheel_axes_body"][:3]; r["initial_wheel_momentum_nms"] = [0, 0, 0]
        three, _ = wheel_rate_capacity_rad_s(Config.from_parameters(r), 300)
        self.assertLess(three, .6*full)
        self.assertGreater(three, .4*full)

    def test_unknown_criterion_rejected(self):
        mission, p = load()
        p["tracking_rate_criterion"] = "whatever"
        with self.assertRaises(ValueError):
            tracking_rate_limit(Config.from_parameters(p), mission, p)


if __name__ == "__main__":
    unittest.main()
