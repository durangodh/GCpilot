"""s20: which bus the radar (SCC) is on, for legacy Hyundai / Genesis cars with an SCC harness (radar on bus 2).

The interface (opendbc_s20.patch) calls a car 'SCC on bus 2' when SCC12 is in the CAN fingerprint of bus 2 and not of
bus 0. But fingerprinting runs before the car safety mode, with the harness relay open: the car side (bus 0) and the
camera side (bus 2) are then one wire and the panda receives every frame on both, so SCC12 is always on bus 0 too and
the SCC harness was never seen (radar parsed on bus 0: 'CAN error' on the road).

Onroad the relay is closed and the buses are apart: SccBusLearner counts SCC12 per bus there and stores the answer
(S20SccBus2). At the next fingerprint, fingerprint_can_recv drops the radar's frames from bus 0 when the radar was
learned on bus 2, so the interface sees it where it really is. A changed answer restarts onroad once (not while
engaged) to fingerprint again.
"""
from collections.abc import Callable

SCC_ADDRS = frozenset((0x420, 0x421, 0x50a, 0x389))  # SCC11, SCC12, SCC13, SCC14
SCC12 = 0x421
CAMERA_SCC = 2 ** 15  # HyundaiFlags.CAMERA_SCC
CANFD = 2 ** 13  # HyundaiFlags.CANFD
PARAM = "S20SccBus2"

# safety modes with the relay open (car and camera side joined): not counted
RELAY_OPEN_SAFETY = ("silent", "noOutput", "elm327")


def applies(CP) -> bool:
  """a non CAN-FD Hyundai / Kia / Genesis: the cars the SCC harness detection is for"""
  return CP.brand == "hyundai" and not CP.flags & CANFD


def fingerprint_can_recv(can_recv: Callable, scc_bus2: bool) -> Callable:
  """can_recv for fingerprinting: without the radar's frames on bus 0 when it was learned on bus 2"""
  if not scc_bus2:
    return can_recv

  def recv(wait_for_one: bool = False):
    return [[c for c in packet if not (c.src == 0 and c.address in SCC_ADDRS)] for packet in can_recv(wait_for_one=wait_for_one)]
  return recv


class SccBusLearner:
  """Counts SCC12 on bus 0 and bus 2 while the relay is closed. update() returns True / False (radar on bus 2 or not)
  once, after a window that shows it on one bus only; None until then."""

  def __init__(self, window_frames: int = 300, min_count: int = 100):
    self.window_frames = window_frames  # 3 s at 100 Hz (SCC12 is 50 Hz)
    self.min_count = min_count
    self.frames = 0
    self.count = {0: 0, 2: 0}
    self.decided: bool | None = None

  def update(self, can_list, relay_closed: bool) -> bool | None:
    if self.decided is not None:
      return None
    if not relay_closed:
      self.frames, self.count = 0, {0: 0, 2: 0}
      return None
    for _, frames in can_list:
      for address, _, src in frames:
        if address == SCC12 and src in self.count:
          self.count[src] += 1
    self.frames += 1
    if self.frames < self.window_frames:
      return None
    c0, c2 = self.count[0], self.count[2]
    if c2 >= self.min_count and c0 == 0:
      self.decided = True
    elif c0 >= self.min_count and c2 == 0:
      self.decided = False
    else:  # no radar, or on both: nothing to learn, look again
      self.frames, self.count = 0, {0: 0, 2: 0}
      return None
    return self.decided
