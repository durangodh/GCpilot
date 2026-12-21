"""
g_blinker cruise_helper's speed camera / bump events, from the planner hook's /dev/shm/s20navi_ctrl.json:
  - while the navigation limit (cam / bump / section) is below the cluster speed: "과속카메라감지" / "과속방지턱감지"
    (slowingDownSpeedNotice / speedBumpNotice) with cruise not engaged by openpilot longitudinal or speed control off
  - engaged: "... 감속중" (slowingDownCamera = g_blinker's slowingDownSpeed / speedBump), the first time in a limit
    zone the longer one (slowingDownSpeedSound / speedBumpSound, 2 s). No sound, as g_blinker.
"""
import json, os, time

CTRL_FILE = os.path.join(os.getenv("S20_NAVI_DIR", "/dev/shm"), "s20navi_ctrl.json")
SOURCES = ("cam", "bump", "section", "boost")
MIN_KPH = 10.0
STALE_S = 2.0
READ_S = 0.25


class NaviEvents:
  def __init__(self, path: str = CTRL_FILE):
    self.path, self.ctrl, self.last_read = path, None, -1e9
    self.alert = self.slowing = self.sound = False
    self.bump = False

  def _read(self, now: float):
    if now - self.last_read < READ_S:
      return
    self.last_read = now
    try:
      with open(self.path) as f:
        self.ctrl = json.load(f)
    except (OSError, ValueError):
      self.ctrl = None

  def update(self, v_kph: float, long_engaged: bool, now: float | None = None, wall: float | None = None) -> str:
    """-> the event name to add this frame ("" for none)"""
    self._read(time.monotonic() if now is None else now)
    c = self.ctrl if isinstance(self.ctrl, dict) else {}
    wall = time.time() if wall is None else wall
    try:
      fresh = abs(wall - float(c.get("t", 0.0))) <= STALE_S
      cap = float(c.get("cap_kph") or 0.0)
    except (TypeError, ValueError):
      fresh, cap = False, 0.0
    if not fresh or c.get("source") not in SOURCES or cap < MIN_KPH:
      self.alert = self.slowing = self.sound = False
      return ""
    if v_kph > cap:  # g_blinker: clu11_speed > apply_limit_speed
      self.bump = c.get("source") == "bump"
      if not self.alert and not self.slowing:
        self.sound = self.slowing = True
      self.alert = True
    else:
      self.alert = False
    if not (long_engaged and c.get("enabled", True)):
      self.sound = False
      if self.alert:
        return "speedBumpNotice" if self.bump else "slowingDownSpeedNotice"
      return ""
    if self.sound:
      self.sound = False
      return "speedBumpSound" if self.bump else "slowingDownSpeedSound"
    if self.alert:
      return "speedBump" if self.bump else "slowingDownCamera"
    return ""
