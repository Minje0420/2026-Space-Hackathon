#!/usr/bin/env bash
# Usage: bash scripts/setup_server.sh cu128   (or: cpu)
# Creates plume_wind/.venv, installs pinned packages, verifies the package, runs the tests and
# the torch preflight. Does not start training.
set -euo pipefail
cd "$(dirname "$0")/.."
FLAVOR="${1:-cu128}"
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --index-url "https://download.pytorch.org/whl/${FLAVOR}" torch==2.7.1 torchvision==0.22.1
python -m pip install numpy==2.3.5 scipy==1.16.3 matplotlib==3.10.6 pytest==8.4.2
python scripts/verify_package.py
python -m pytest -q --junitxml verification/pytest_server.xml
DEVICE=cuda
if [ "$FLAVOR" = "cpu" ]; then DEVICE=cpu; fi
python scripts/preflight.py --require-torch --device "$DEVICE"
echo "Server ready. Start training with:  python train.py --device $DEVICE"
