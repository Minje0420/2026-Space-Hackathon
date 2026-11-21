import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@pytest.fixture(scope="session")
def cfg():
    with open(ROOT / "configs" / "default.json", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="session")
def base_params(cfg):
    p = dict(cfg["simulation"])
    p.update({"size": 128, "gsd_m": 30.0, "wind_speed_mps": 4.0, "wind_toward_deg": 60.0, "dt1_s": 15.0, "dt2_s": 20.0,
              "emission_kgph": 1500.0, "turbulence_intensity": 0.15, "diffusivity_m2ps": 3.0, "puff_amplitude": 0.4})
    return p


@pytest.fixture(scope="session")
def sample(base_params):
    from plume_wind.synth import simulate_sample
    return simulate_sample(base_params, 123)


@pytest.fixture(scope="session")
def data_dir():
    d = ROOT / "data" / "synthetic"
    if not (d / "manifest.json").exists():
        pytest.skip("synthetic data not generated (run scripts/prepare_data.py)")
    return d
