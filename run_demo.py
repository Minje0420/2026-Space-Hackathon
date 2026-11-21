"""Run only the clearly labelled synthetic interface examples."""

from run_pipeline import main

if __name__ == "__main__":
    raise SystemExit(main(force_mode="fixture", extra_python_map_keys=("root", "methane_ai", "orbit_local", "velocity_v4")))
