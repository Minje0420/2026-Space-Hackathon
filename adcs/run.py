"""Standalone adcs command. No imports from sibling directories."""
from pathlib import Path
from _interface.cli import main


def run_model(request, inputs):
    from src.model import run_model as analyze_attitude

    return analyze_attitude(request, inputs)


if __name__ == '__main__':
    raise SystemExit(main('adcs', Path(__file__).resolve().parent, run_model))
