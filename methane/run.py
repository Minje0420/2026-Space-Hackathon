"""Standalone methane command. No imports from sibling directories."""
from pathlib import Path
from _interface.cli import main
from src.model import run_model

if __name__ == '__main__':
    raise SystemExit(main('methane', Path(__file__).resolve().parent, run_model))
