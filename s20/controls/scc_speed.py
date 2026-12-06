"""s20: the stock SCC's set speed moved by openpilot with the wheel's RES+ / SET- buttons (CLU11 to the radar), for the
Genesis DH with the SCC harness when openpilot longitudinal is off:

- speed cameras, bumps, section limits (S20NaviSpeedCtrl), route / NOO turns and camera curves (TurnVisionControl): the
  lowest of their caps, as plannerd's navi hook writes it (cap_all_kph in /dev/shm/s20navi_ctrl.json), lowers the set
  speed; once the cap is gone the driver's own set speed comes back
- SccSmootherSyncGasPressed (g_blinker sync_gas_speed): while the gas is held (no button) and the speed + 3 is above
  the set speed, the set speed follows to the speed + 3

The driver's set speed is what the SCC showed when it came on and after the driver's own button presses. A press of the
driver's while a cap is lower makes that cap not apply until it ends. Presses go out in short trains (a few frames of the
button, then a pause for the SCC to take it) so every one moves the set speed by one step. The panda lets RES+ / SET-
through only while MAIN and the SCC are on (opendbc_s20.patch, hyundai.h).
"""
import json
import os
import random
import time

from opendbc.car.hyundai import hyundaican
from opendbc.car.hyundai.values import Buttons

MIN_KPH = 30   # the SCC's lowest set speed
MAX_KPH = 150
SYNC_MARGIN = 3  # g_blinker SccSmoother SYNC_MARGIN
DRIVER_HOLDOFF_FRAMES = 150   # 1.5 s after the driver's own button press before the set speed is read back
PRESS_FRAMES = (2, 4)         # frames a button is sent (100 Hz)
GAP_FRAMES = (6, 10)          # frames without a press after it, for the SCC to show the new set speed
CAP_MAX_AGE = 2.0             # s: an older cap file is no cap
CAP_READ_FRAMES = 20          # read the cap file at 5 Hz

CTRL_FILE = os.path.join(os.getenv("S20_NAVI_DIR", "/dev/shm"), "s20navi_ctrl.json")


def read_cap(path: str = CTRL_FILE, now: float | None = None) -> float | None:
  try:
    with open(path) as f:
      d = json.load(f)
  except (OSError, ValueError):
    return None
  now = time.time() if now is None else now
  cap = d.get("cap_all_kph")
  if cap is None or now - float(d.get("t", 0.)) > CAP_MAX_AGE:
    return None
  return float(cap)


class SccSpeedButtons:
  def __init__(self, rng: random.Random | None = None):
    self.rng = rng or random.Random()
    self.reset()

  def reset(self):
    self.user_kph: int | None = None
    self.holdoff = 0
    self.press_left = 0
    self.gap_left = 0
    self.button = 0
    self.cap_ignored = False

  def target(self, cap_kph: float | None) -> int | None:
    if self.user_kph is None:
      return None
    if cap_kph is None or self.cap_ignored:
      return self.user_kph
    return min(self.user_kph, max(MIN_KPH, int(round(cap_kph))))

  def update(self, active: bool, set_kph: int, driver_button: bool, gas_pressed: bool, v_cluster_kph: float,
             cap_kph: float | None, gas_sync: bool) -> int:
    """one 100 Hz step -> the button to send now (0: none). active: the SCC is on (and nothing else sends buttons)"""
    if not active or set_kph <= 0:
      self.reset()
      return 0
    if cap_kph is None:
      self.cap_ignored = False
    if self.user_kph is None:
      self.user_kph = set_kph

    if driver_button:
      self.holdoff = DRIVER_HOLDOFF_FRAMES
      self.press_left = self.gap_left = 0
      return 0
    if self.holdoff > 0:
      self.holdoff -= 1
      if self.holdoff == 0:
        self.user_kph = set_kph  # the driver's choice
        self.cap_ignored = cap_kph is not None and set_kph > cap_kph
      return 0

    if gas_sync and gas_pressed and int(v_cluster_kph) + SYNC_MARGIN > self.user_kph:
      self.user_kph = max(MIN_KPH, min(MAX_KPH, int(v_cluster_kph) + SYNC_MARGIN))

    if self.press_left > 0:
      self.press_left -= 1
      return self.button
    if self.gap_left > 0:
      self.gap_left -= 1
      return 0

    target = self.target(cap_kph)
    if target is None or target == set_kph:
      return 0
    self.button = Buttons.RES_ACCEL if target > set_kph else Buttons.SET_DECEL
    self.press_left = self.rng.randint(*PRESS_FRAMES) - 1
    self.gap_left = self.rng.randint(*GAP_FRAMES)
    return self.button


class SccSpeedSender:
  """card's side: carState / the raw CLU11 in, CLU11 frames out"""

  def __init__(self, CP, packer, params_get=None):
    self.CP = CP
    self.packer = packer
    self.ctrl = SccSpeedButtons()
    self.cap_kph: float | None = None
    self.gas_sync = False
    self.frame = 0
    if params_get is None:
      from s20.navi import params_extra
      params_get = params_extra.get_int
    self.params_get = params_get

  def update(self, CS, clu11, driver_button: bool, busy: bool) -> list:
    """CS: carState; clu11: the car's last CLU11 (copied into ours); busy: openpilot sends its own cancel / resume"""
    self.frame += 1
    if self.frame % CAP_READ_FRAMES == 1:
      self.cap_kph = read_cap()
      try:
        self.gas_sync = bool(self.params_get("SccSmootherSyncGasPressed"))
      except Exception:
        self.gas_sync = False
    cs = CS.cruiseState
    active = cs.enabled and cs.available and not CS.brakePressed and not busy and clu11 is not None
    set_kph = int(round(cs.speed * 3.6)) if active else 0
    button = self.ctrl.update(active, set_kph, driver_button, CS.gasPressed, CS.vEgoCluster * 3.6, self.cap_kph, self.gas_sync)
    if not button:
      return []
    alive = (int(clu11["CF_Clu_AliveCnt1"]) + 1) % 0x10
    return [hyundaican.create_clu11(self.packer, alive, clu11, button, self.CP)]


def scc_speed_supported(CP) -> bool:
  """the stock SCC (openpilot longitudinal off) on the Genesis DH with the SCC harness: where the panda takes the buttons"""
  from s20.controls.mad import mad_enabled
  return not CP.openpilotLongitudinalControl and mad_enabled(CP)
