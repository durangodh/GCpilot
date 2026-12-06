"""
The navigation speed cap in openpilot's longitudinal planner (S20 only; S20NaviSpeedCtrl, on by default).

Every planner cycle (20 Hz): the guide file from s20navid -> speed_events -> NaviSpeed.cap. With the setting on and
openpilot longitudinal control, the cruise speed is lowered to the cap and, while it is, the cruise deceleration
bound widens from master's -0.5 m/s^2 to -(planned decel + 0.2) clipped to [-2.5, -1.2] (g_blinker
longitudinal_limits) so the car follows the planned profile. What the limiter sees always goes to
/dev/shm/s20navi_ctrl.json for the screen (s20uid), also with the setting off, with the speed it holds to now and
why (apply_kph / apply_source: cam, bump, section, boost, vturn, route, noo, lead) for next to the set speed.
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
    from s20.glb.noo_speed import NooSpeed
    self.noo = NooSpeed()  # g_blinker NOO turn decel / route curve decel
    from s20.glb.vision_curve import VisionCurveCap
    self.vision = VisionCurveCap()  # g_blinker camera curve decel (TurnVisionControl)

  def apply(self, v_cruise: float, v_ego: float, op_long: bool, a_cruise_min: float, brake_pressed: bool = False,
            sm=None, lead_kph: float | None = None):
    """-> (v_cruise m/s, cruise accel lower bound m/s^2); sm: plannerd's SubMaster (modelV2, carState) for the curve;
    lead_kph: the lead slowdown's cap when it lowered the set speed (s20/controls/lead_speed.py)"""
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
    # s20: the lowest cap of every setting that is on, for the stock SCC's set speed (s20/controls/scc_speed.py via CTRL_FILE)
    caps = [(cap_kph, info.get("source", ""))] if (self.settings["S20NaviSpeedCtrl"] and cap_kph is not None) else []
    # what the speed is held to now and why (g_blinker applySource, next to the set speed on the screen): the cap that
    # lowered the set speed last is the lowest one
    apply_kph, apply_src = (lead_kph, "lead") if (op_long and lead_kph is not None) else (None, "")
    active = bool(self.settings["S20NaviSpeedCtrl"]) and op_long and cap_kph is not None and cap_kph / 3.6 < v_cruise
    if active:
      v_cruise = cap_kph / 3.6
      apply_kph, apply_src = cap_kph, info.get("source", "")
      a_cruise_min = min(a_cruise_min, max(-2.5, min(-1.2, -(decel + 0.2))))
    # g_blinker NOO turn / route curve decel (their own settings, openpilot longitudinal only)
    try:
      noo_kph, noo_decel, noo_src = self.noo.cap(v_ego, brake_pressed)
    except Exception:
      noo_kph, noo_decel, noo_src = None, 0.0, ""
    if noo_kph is not None:
      caps.append((noo_kph, noo_src))
    if op_long and noo_kph is not None and noo_kph / 3.6 < v_cruise:
      v_cruise = noo_kph / 3.6
      apply_kph, apply_src = noo_kph, noo_src
      a_cruise_min = min(a_cruise_min, max(-2.5, min(-1.2, -(noo_decel + 0.2))))
      info = dict(info, noo_source=noo_src, noo_kph=round(noo_kph, 1))
      active = True
    # g_blinker camera curve decel: the model's path ahead (TurnVisionControl, openpilot longitudinal only)
    try:
      if sm is not None:
        model_ok = bool(sm.valid.get("modelV2", True) and sm.alive.get("modelV2", True))
        vis_kph, vis_decel = self.vision.cap(sm["modelV2"], model_ok, v_ego, float(sm["carState"].aEgo))
      else:
        vis_kph, vis_decel = None, 0.0
    except Exception:
      vis_kph, vis_decel = None, 0.0
    if vis_kph is not None:
      info = dict(info, vision_kph=round(vis_kph, 1))
      caps.append((vis_kph, "vturn"))
    if op_long and vis_kph is not None and vis_kph / 3.6 < v_cruise:
      v_cruise = vis_kph / 3.6
      apply_kph, apply_src = vis_kph, "vturn"
      a_cruise_min = min(a_cruise_min, max(-2.5, min(-1.2, -(vis_decel + 0.2))))
      info = dict(info, noo_source="vision", noo_kph=round(vis_kph, 1))
      active = True
    if not op_long and caps:  # the stock SCC: the lowest cap moves its set speed (s20/controls/scc_speed.py)
      apply_kph, apply_src = min(caps, key=lambda c: c[0])
    if now - self.last_write > 0.25:
      self.last_write = now
      # g_blinker xStop (the model plan's end) for card's MAD resume rules (s20/controls/mad.py)
      try:
        x = sm["modelV2"].position.x if sm is not None else []
        info = dict(info, x_stop=round(float(x[-1]), 1) if len(x) else 0.0)
      except Exception:
        pass
      try:
        with open(CTRL_FILE + ".tmp", "w") as f:
          json.dump(dict(info, active=active, enabled=bool(self.settings["S20NaviSpeedCtrl"]), t=time.time(),
                         cap_all_kph=round(min(k for k, _ in caps), 1) if caps else None,
                         apply_kph=round(apply_kph, 1) if apply_kph is not None else None, apply_source=apply_src), f)
        os.replace(CTRL_FILE + ".tmp", CTRL_FILE)
      except OSError:
        pass
    return v_cruise, a_cruise_min

  def lead_slowdown(self) -> bool:
    """S20LeadSlowdown: a lead closing in lowers the cruise speed early (s20/controls/lead_speed.py)"""
    return bool(self.settings.get("S20LeadSlowdown", 1))

  def signal_stop_go(self) -> bool:
    """S20SignalStopGo: the model may decide the speed (stop at red lights, go at green ones; s20/controls/signal_stop.py)"""
    return bool(self.settings.get("S20SignalStopGo", 1))
