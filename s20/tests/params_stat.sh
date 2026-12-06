#!/bin/bash
# Read-only: why 'paramsd Temporary Error' (차량 학습 일시 오류) shows (see params_stat.py). While driving:
#   bash /root/openpilot/s20/tests/params_stat.sh [seconds=120]
cd "$(dirname "$0")/../.." || exit 1
source .venv/bin/activate || exit 1
export S20=1 PYTHONPATH=$PWD
python s20/tests/params_stat.py "$@"
