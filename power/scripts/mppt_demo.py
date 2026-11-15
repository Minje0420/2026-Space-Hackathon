"""Compare P&O MPPT with the true maximum power point and with a fixed voltage.

  python scripts/mppt_demo.py
Numbers use illustrative cell assumptions (see src/mppt.py), not a datasheet.
"""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.mppt import PVString, leo_profile, simulate_orbit


def main():
    array = PVString()
    v_fixed = array.maximum_power_point(1361, 28)[0]
    result = simulate_orbit(array, leo_profile(), fixed_voltage=v_fixed)
    result["fixed_voltage_v"] = v_fixed
    result["mpp_hot_80c"] = array.maximum_power_point(1361, 80)
    result["mpp_cold_minus20c"] = array.maximum_power_point(1361, -20)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
