#!/bin/bash
# Read-only: why the driving screen looks dark, the camera picture or the display.
#   bash /root/openpilot/s20/tests/dark_stat.sh
# Prints how bright the road camera's newest picture is (mean luma 0-255 over the whole frame and the middle, the share
# of black / clipped pixels, colour) and the display backlight against its maximum, and saves that picture as
# /s20share/log/dark_<time>.png (what the camera gives, before the screen app draws it).
cd "$(dirname "$0")/../.." || exit 1
source .venv/bin/activate || exit 1
export S20=1 PYTHONPATH=$PWD
python - <<'PY'
import glob, os, sys, time
import numpy as np
sys.path.insert(0, "s20/camerad")
from ring import Ring, nv12_to_png

SHARE = os.getenv("S20_SHARE", "/s20share")
def rd(f):
  try:
    with open(f) as fh: return fh.read().strip()
  except OSError: return None

try:
  r = Ring(os.path.join(SHARE, "road.ring"))
except (OSError, AssertionError) as e:
  print(f"no camera picture ({e}): the camera runs only while driving or in the preview")
  r = None
if r is not None:
  got = r.read(r.latest_id()) if r.latest_id() >= 0 else None
  if got is None:
    print("camera ring has no complete frame now: try again")
  else:
    fid, _, _, data = got
    w, h = r.width, r.height
    y = np.frombuffer(data, np.uint8, w * h).reshape(h, w)
    uv = np.frombuffer(data, np.uint8, w * h // 2, w * h).reshape(h // 2, w // 2, 2).astype(np.int16) - 128
    mid = y[h // 4:3 * h // 4, w // 4:3 * w // 4]
    print(f"camera frame {fid} ({w}x{h}): mean luma {y.mean():.0f} (middle {mid.mean():.0f}) of 255,"
          f" black (<16) {100 * (y < 16).mean():.1f} %, clipped (>250) {100 * (y > 250).mean():.1f} %,"
          f" colour {np.abs(uv).mean():.1f}")
    print("  normal daylight road: mean luma about 90-130; much lower = the camera exposes dark")
    os.makedirs(os.path.join(SHARE, "log"), exist_ok=True)
    png = os.path.join(SHARE, "log", time.strftime("dark_%Y%m%d_%H%M%S.png"))
    nv12_to_png(bytes(data), w, h, png)
    print(f"  saved {png}")

for d in sorted(glob.glob("/sys/class/backlight/*")):
  b, a, m = rd(d + "/brightness"), rd(d + "/actual_brightness"), rd(d + "/max_brightness")
  if b and m and m.isdigit() and int(m) > 0:
    print(f"display {os.path.basename(d)}: backlight {b} (actual {a}) of {m} = {100 * int(a or b) / int(m):.0f} %")
PY
