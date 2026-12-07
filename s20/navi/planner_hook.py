"""
The navigation speed cap in the longitudinal planner on the phone ROM (S20NaviSpeedCtrl, on by default), from s20_dev
(s20/navi/planner_hook.py) without its NOO / camera-curve / lead parts, which the phone ROM does not have.

Every planner cycle: the guide file from s20navid -> speed_events -> NaviSpeed.cap (speed cameras, speed bumps,
section enforcement, g_blinker cruise_helper). With the setting on and openpilot longitudinal control, the cruise speed
is lowered to the cap and, while it is, the cruise deceleration bound widens from -0.5 m/s^2 to -(planned decel + 0.2)
clipped to [-2.5, -1.2] (g_blinker longitudinal_limits) so the car follows the planned profile. What the limiter sees
goes to /dev/shm/s20navi_ctrl.json for the HUD (s20/hud/remote_hud.py), also with the setting off.
"""
import json, os, time

from s20.navi import params_extra
from s20.navi.speed import GuideReader, NaviSpeed, speed_events

CTRL_FILE = os.path.join(os.getenv("S20_NAVI_DIR", "/dev/shm"), "s20navi_ctrl.json")


class NaviPlannerHook:
  def __init__(self):
    self.settings = params_extra.values()
    self.speed = NaviSpeed(self.settings)
    self.guide = GuideReader()
    self.last_settings = self.last_write = 0.0

  def apply(self, v_cruise: float, v_ego: float, op_long: bool, a_cruise_min: float):
    """-> (v_cruise m/s, cruise accel lower bound m/s^2)"""
    now = time.monotonic()
    if now - self.last_settings > 1.0:
      self.last_settings = now
      self.settings = params_extra.values()
      self.speed.set(self.settings)
    try:
      ev = speed_events(self.guide.read(), time.time())
      cap_kph, decel, info = self.speed.cap(ev, v_ego, now)
    except Exception:
      cap_kph, decel, info = None, 0.0, {}
    enabled = bool(self.settings["S20NaviSpeedCtrl"])
    active = enabled and op_long and cap_kph is not None and cap_kph / 3.6 < v_cruise
    apply_kph, apply_src = None, ""
    if active:
      v_cruise = cap_kph / 3.6
      apply_kph, apply_src = cap_kph, info.get("source", "")
      a_cruise_min = min(a_cruise_min, max(-2.5, min(-1.2, -(decel + 0.2))))
    if now - self.last_write > 0.25:
      self.last_write = now
      try:
        with open(CTRL_FILE + ".tmp", "w") as f:
          json.dump(dict(info, active=active, enabled=enabled, t=time.time(),
                         cap_all_kph=round(cap_kph, 1) if (enabled and cap_kph is not None) else None,
                         apply_kph=round(apply_kph, 1) if apply_kph is not None else None, apply_source=apply_src), f)
        os.replace(CTRL_FILE + ".tmp", CTRL_FILE)
      except OSError:
        pass
    return v_cruise, a_cruise_min
