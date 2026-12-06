#!/bin/bash
# Read-only: where the driving model's dropped frames come from (see drop_stat.py). Ignition on, openpilot driving:
#   bash /root/openpilot/s20/tests/drop_stat.sh [seconds=60]
cd "$(dirname "$0")/../.." || exit 1
source .venv/bin/activate || exit 1
export S20=1 PYTHONPATH=$PWD
python s20/tests/drop_stat.py "$@"
