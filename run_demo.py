"""Run only the clearly labelled synthetic interface examples."""

from run_pipeline import main

if __name__ == "__main__":
    raise SystemExit(main(force_mode="fixture"))
