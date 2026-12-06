"""Read-only: where the driving model's dropped frames come from ('Driving Model Lagging'). Every road frame modeld
skipped (a gap in modelV2.frameId) is shown with the send times around it, in ms after the frame before it was sent:
  road / wide k-1 sent, model k-1 published, road / wide k sent, model k+1 published ...
and called
  'camera burst': frames k and k+1 sent less than 20 ms apart (s20camerad caught up after a stall: modeld only takes
                  the newest);
  'wide late':    the wide frame of k-1 sent 40 ms or more after its road frame (modeld waited for it);
  'model late':   model k-1 published 50 ms or more after road k-1 (modeld itself too slow);
  'other'.
  bash /root/openpilot/s20/tests/drop_stat.sh [seconds=60]
"""
import sys
import time
from collections import Counter
from itertools import pairwise

from openpilot.cereal import messaging


def classify(k, road, wide, model) -> tuple[str, str]:
  """road / wide: frame id -> send time (ns); model: frame id -> (publish time ns, execution ms)"""
  t0 = road.get(k - 1)
  if t0 is None:
    return "other", f"frame {k}: frame {k - 1} not seen"
  def ms(t):
    return f"{(t - t0) / 1e6:6.1f}" if t is not None else "     -"
  m_prev = model.get(k - 1)
  nxt = next((i for i in range(k + 1, k + 12) if i in model), None)
  run = f" ({m_prev[1]:.0f} ms run)" if m_prev else ""
  line = f"frame {k}: wide {k - 1} {ms(wide.get(k - 1))}, model {k - 1} {ms(m_prev[0] if m_prev else None)}{run}"
  line += f", road {k} {ms(road.get(k))}, wide {k} {ms(wide.get(k))}, road {k + 1} {ms(road.get(k + 1))}"
  if nxt is not None:
    line += f", model {nxt} {ms(model[nxt][0])}"
  r_k, r_k1 = road.get(k), road.get(k + 1)
  if r_k is not None and r_k1 is not None and r_k1 - r_k < 20e6:
    return "camera burst", line
  if wide.get(k - 1) is not None and wide[k - 1] - t0 >= 40e6:
    return "wide late", line
  if m_prev is not None and m_prev[0] - t0 >= 50e6:
    return "model late", line
  return "other", line


def main(secs: float) -> None:
  socks = {n: messaging.sub_sock(n, conflate=False, timeout=20) for n in ("narrowRoadCameraState", "wideRoadCameraState", "modelV2")}
  road: dict[int, int] = {}
  wide: dict[int, int] = {}
  model: dict[int, tuple[int, float]] = {}
  print(f"listening {secs:.0f} s (nothing is sent)...")
  end = time.monotonic() + secs
  while time.monotonic() < end:
    for name, sock in socks.items():
      for m in messaging.drain_sock(sock):
        if name == "narrowRoadCameraState":
          road[m.narrowRoadCameraState.frameId] = m.logMonoTime
        elif name == "wideRoadCameraState":
          wide[m.wideRoadCameraState.frameId] = m.logMonoTime
        else:
          model[m.modelV2.frameId] = (m.logMonoTime, m.modelV2.modelExecutionTime * 1000)
    time.sleep(0.005)

  if not model:
    print("no modelV2: openpilot is not running")
    return
  ids = sorted(model)
  skipped = [k for a, b in pairwise(ids) for k in range(a + 1, b)]
  cam_skipped = sum(b - a - 1 for a, b in pairwise(sorted(road)) if b - a > 1)
  print(f"road frames {len(road)} (ids skipped by the camera: {cam_skipped}), model runs {len(model)}, frames modeld skipped {len(skipped)}")
  kinds: Counter = Counter()
  for k in skipped:
    kind, line = classify(k, road, wide, model)
    kinds[kind] += 1
    print(f"  {kind:12s} {line}")
  if kinds:
    print("summary: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))


if __name__ == "__main__":
  main(float(sys.argv[1]) if len(sys.argv) > 1 else 60.0)
