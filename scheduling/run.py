"""Standalone scheduling command. No imports from sibling directories."""
from pathlib import Path
from _interface.cli import main
from src.model import run_model

if __name__ == '__main__':
    raise SystemExit(main('scheduling', Path(__file__).resolve().parent, run_model))
