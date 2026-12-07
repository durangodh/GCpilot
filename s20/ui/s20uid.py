#!/usr/bin/env python3
"""
UI data for the S20 screen app (s20/ui/app): openpilot state plus the model's path, lane lines, road edges and lead,
already projected into the road camera frame (1928x1208 px, the frame s20camerad publishes), written as JSON to
/s20share/ui.json about 20 times a second. The Android app draws the camera frame and this on top.
"""
import json, os, time
import numpy as np

from openpilot.cereal import messaging, log
from openpilot.common.params import Params
from s20.ui.settings_bridge import SettingsBridge
from s20.ui.tune_view import applied_tune
from s20.ui.alert_sound import alert_sound
from s20.ui.glb_alerts import present, navi_alert
from s20.ui.hud_extra import SelfdriveWatch, SteerTarget, CanChips, Latest, PlanSource, battery, traffic_light
from s20.ui.navi_map import NaviMap
from s20.thermal import cpu_display, read_max
from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.common.transformations.camera import view_frame_from_device_frame

SHARE = os.getenv("S20_SHARE", "/s20share")
OUT = os.path.join(SHARE, "ui.json")
CAM = DEVICE_CAMERAS[("pc", "unknown")].narrow_road  # the bridge makes the S20 frames look like this camera
HEIGHT_INIT = 1.22
MIN_DIST, MAX_DIST = 10.0, 100.0


def project(T: np.ndarray, pts: np.ndarray) -> np.ndarray:
  p = T @ pts.T
  ok = p[2] > 1e-3
  return (p[:2, ok] / p[2, ok]).T


def line_polygon(T, line: np.ndarray, half_w: float, z_off: float, max_x: float) -> list:
  pts = line[(line[:, 0] >= 0) & (line[:, 0] <= max_x)]
  if len(pts) < 2:
    return []
  left = pts + np.array([0, -half_w, z_off]); right = pts + np.array([0, half_w, z_off])
  l, r = project(T, left), project(T, right)
  n = min(len(l), len(r))
  if n < 2:
    return []
  poly = np.concatenate([l[:n], r[:n][::-1]])
  return np.round(poly).astype(int).tolist()


def offroad_info(params: Params) -> dict:
  """Home screen data like the comma 3 offroad screen: version and the offroad alerts (Offroad_* params)."""
  def s(k):
    try:
      v = params.get(k)
      return v.decode() if isinstance(v, bytes) else (v or "")
    except Exception:
      return ""
  alerts = []
  for k in params.all_keys():
    k = k.decode() if isinstance(k, bytes) else k
    if not k.startswith("Offroad_"):
      continue
    try:
      a = params.get(k)
    except Exception:
      continue
    if isinstance(a, (bytes, str)):
      try:
        a = json.loads(a)
      except Exception:
        a = None
    if isinstance(a, dict) and a.get("text"):
      alerts.append({"key": k[8:], "severity": int(a.get("severity", 0)), "text": a["text"].replace("%1", str(a.get("extra", "")))})
  alerts.sort(key=lambda a: -a["severity"])
  return {"version": s("Version"), "branch": s("GitBranch"), "commit": s("GitCommit")[:7], "dongle": s("DongleId"),
          "alerts": alerts}


NAVI_DIR = os.getenv("S20_NAVI_DIR", "/dev/shm")


def route_summary(root: dict):
  """The bottom-right navi panel of g_blinker's EON screen: instruction, turn, distance, ETA, road / safety text."""
  times = root.get("stream_updated_at_ms") or {}
  g = root.get("guidance_current") if isinstance(root.get("guidance_current"), dict) else {}
  r = root.get("route") if isinstance(root.get("route"), dict) else {}
  v = root.get("vehicle") if isinstance(root.get("vehicle"), dict) else {}
  sp = root.get("speed") if isinstance(root.get("speed"), dict) else {}
  if not g or time.time() - float(times.get("guidance_current", 0)) / 1000 > 35:
    return None
  def num(d, k):
    try:
      return float(d.get(k))
    except (TypeError, ValueError):
      return -1.0
  def txt(d, k):
    s = d.get(k)
    return s.strip() if isinstance(s, str) else ""
  dist, remain_dist = num(g, "distance_m"), num(r, "remain_distance_m")
  # only while a route is guided: the nav app sends guidance with nothing in it when no destination is set, which left
  # an empty panel (just the straight arrow) on the screen
  if dist <= 0 and remain_dist <= 0:
    return None
  return {"title": txt(g, "main_text") or txt(g, "road_name") or "경로 안내", "turn_type": int(num(g, "turn_type")),
          "turn_text": txt(g, "main_text"), "dist": dist, "remain_time": num(r, "remain_time_sec"),
          "remain_dist": remain_dist, "road": txt(sp, "sdi_description") or txt(v, "road_name"),
          "sdi": bool(txt(sp, "sdi_description"))}


def navi_out(navi: dict, nmap, settings: dict) -> dict:
  """navi for the screen. '오른쪽 지도 그림' (ShowMapboxMap) off hides the whole right side right away like g_blinker,
  whose map window (map, turn instructions, ETA) disappears with it: the map picture and the bottom-right panel."""
  if not (settings or {}).get("ShowMapboxMap", 1):
    return {k: v for k, v in navi.items() if k != "route"}
  return dict(navi, map=nmap) if nmap else navi


def lead_box(T, lead, path, z_off):
  """g_blinker lead frame: projected points 1.2 m left / right of the lead at the path height."""
  idx = int(np.searchsorted(path[:, 0], lead.dRel).clip(0, len(path) - 1))
  z = path[idx, 2] + z_off
  p = project(T, np.array([[lead.dRel, -lead.yRel - 1.2, z], [lead.dRel, -lead.yRel + 1.2, z]]))
  if len(p) < 2:
    return None
  return {"xl": int(min(p[0, 0], p[1, 0])), "xr": int(max(p[0, 0], p[1, 0])), "y": int((p[0, 1] + p[1, 1]) / 2),
          "d": round(lead.dRel, 1), "v": round(lead.vRel, 1), "radar": bool(lead.radar)}


def read_tpms():
  """[fl, fr, rl, rr] psi from s20tpmsd (TPMS11), or None when it is older than 5 s"""
  try:
    with open(os.path.join(NAVI_DIR, "s20_tpms.json")) as f:
      d = json.load(f)
    return d["psi"] if time.time() - d.get("t", 0) < 5 else None
  except (OSError, ValueError, KeyError):
    return None


_calib_cache: dict = {"t": 0.0, "v": {}}
_car_cache: dict = {"t": 0.0, "v": ""}


def last_car(params) -> str:
  """the car openpilot recognised last (card's CarParamsPersistent), shown while it is off; read every 10 s"""
  now = time.monotonic()
  if now - _car_cache["t"] < 10.0:
    return _car_cache["v"]
  name = ""
  try:
    raw = params.get("CarParamsPersistent")
    if raw:
      from opendbc.car.structs import car
      with car.CarParams.from_bytes(raw) as cp:
        name = str(cp.carFingerprint)
  except Exception:
    name = ""
  _car_cache.update(t=now, v=name)
  return name


def calib_info(params, live=None) -> dict:
  """Mount angles and calibration progress like comma's settings (device.py _update_calib_description): the live
  calibration while openpilot runs, else the stored CalibrationParams; steering delay (LiveDelay) and torque
  (LiveTorqueParameters) progress. Params read at most every 5 s."""
  now = time.monotonic()
  if live is None and now - _calib_cache["t"] < 5.0:
    return _calib_cache["v"]
  out = {"calib_status": "none", "calib_perc": 0, "calib_rpy": [], "lag_perc": -1, "torque_perc": -1}
  try:
    c = live
    if c is None:
      raw = params.get("CalibrationParams")
      if raw:
        c = messaging.log_from_bytes(raw, log.Event).extrinsicsCalibration
    if c is not None:
      out["calib_status"] = str(c.calStatus)
      out["calib_perc"] = int(c.calPerc)
      if len(c.rpyCalib) == 3:
        out["calib_rpy"] = [round(float(np.degrees(x)), 1) for x in c.rpyCalib]
  except Exception:
    pass
  try:
    raw = params.get("LiveDelay")
    if raw:
      out["lag_perc"] = int(messaging.log_from_bytes(raw, log.Event).lateralDelay.calPerc)
  except Exception:
    pass
  try:
    raw = params.get("LiveTorqueParameters")
    if raw:
      t = messaging.log_from_bytes(raw, log.Event).lateralTorqueParameters
      if t.useParams:
        out["torque_perc"] = int(t.calPerc)
  except Exception:
    pass
  _calib_cache.update(t=now, v=out)
  return out


_guide: dict = {"root": None}  # the last guide file navi_status read, for the screen's map (s20/ui/navi_map.py)


def navi_status() -> dict:
  """The phone nav app link (s20navid guide file) and what the speed control acts on (planner_hook ctrl file)."""
  out = {"conn": False, "source": "", "road_limit": 0, "cam": None, "hud": None, "remote": None, "blinker": None}
  _guide["root"] = None
  try:  # g_blinker Bluetooth remote and DH B-CAN ESP32 blinker (s20/glb): link and last command / tap
    from s20.glb.hud_remote import hud_status as remote_status
    from s20.glb.bcan_blinker_core import hud_status as blinker_status
    out["remote"], out["blinker"] = remote_status(), blinker_status()
  except Exception:
    pass
  try:  # g_blinker NooRouteSteer share (controlsd, s20/glb/route_steer.py)
    with open("/dev/shm/s20_route_steer.json") as f:
      r = json.load(f)
    if time.time() - r.get("t", 0) < 2:
      out["route_steer"] = {"mode": int(r.get("mode", 0)), "blend": float(r.get("blend", 0.0))}
  except (OSError, ValueError):
    pass
  try:  # S20 HUD phone link (s20/hud/remote_hud.py)
    with open(os.path.join(NAVI_DIR, "s20hud.json")) as f:
      h = json.load(f)
    if time.time() - h.get("t", 0) < 3:
      out["hud"] = {"connected": bool(h.get("connected")), "ip": h.get("ip") or ""}
  except (OSError, ValueError):
    pass
  try:
    g = os.path.join(NAVI_DIR, "s20navi_guide.json")
    if time.time() - os.path.getmtime(g) < 5:
      with open(g) as f:
        root = json.load(f)
      out["conn"], out["source"] = True, root.get("source") or ""
      _guide["root"] = root
      out["route"] = route_summary(root)
      out["signal"] = traffic_light(root)  # the traffic light panel (red / left arrow / green, seconds left)
  except (OSError, ValueError):
    pass
  try:
    with open(os.path.join(NAVI_DIR, "s20navi_ctrl.json")) as f:
      c = json.load(f)
    if time.time() - c.get("t", 0) < 2:
      out["road_limit"] = int(c.get("road_limit_kph") or 0)
      if c.get("source"):
        out["cam"] = {k: c.get(k) for k in ("source", "dist", "limit", "cap_kph", "active", "enabled", "section_avg")}
      if c.get("apply_source") and c.get("apply_kph") is not None:  # the slowdown reason next to the set speed
        out["apply"] = {"kph": float(c["apply_kph"]), "source": str(c["apply_source"])}
  except (OSError, ValueError):
    pass
  return out


def write_error(text: str) -> None:
  """the crash for the app's error screen (like comma's "openpilot failed to start" window)"""
  try:
    path = os.path.join(SHARE, "ui_error.json")
    with open(path + ".tmp", "w") as f:
      json.dump({"t": time.time(), "where": "s20uid", "text": text[-6000:]}, f)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)
  except OSError:
    pass


_focus_written = None
FOCUS_FIXED = 155  # main camera focus x100 HAL units, always fixed (no setting: far, 3 m still sharp)


def focus_text(v) -> str:
  """the camera bridge's focus file text (x100 HAL units, 0 = autofocus)"""
  try:
    v = int(v)
  except (TypeError, ValueError):
    v = 155
  return "auto" if v <= 0 else f"{v / 100:.2f}d"


def focus_file(v):
  """the fixed focus -> /s20share/focus.txt, which the camera bridge reads every second (live, no restart)"""
  global _focus_written
  t = focus_text(v)
  if t == _focus_written:
    return
  try:
    tmp = os.path.join(SHARE, "focus.tmp")
    with open(tmp, "w") as f:
      f.write(t + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(SHARE, "focus.txt"))
    _focus_written = t
  except OSError:
    pass


def write_settings_meta(bridge) -> None:
  """the settings' defaults and ranges for the app's settings screen (default value, "변경됨", reset), once a start"""
  try:
    path = os.path.join(SHARE, "settings_meta.json")
    with open(path + ".tmp", "w") as f:
      json.dump(bridge.meta(), f, separators=(",", ":"))
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)
  except OSError:
    pass


def car_params_from_params(params):
  """CarParams card stored at its start (carParams itself comes every 50 s: s20uid may start between two)"""
  try:
    raw = params.get("CarParams")
    if raw:
      from opendbc.car.structs import car
      return car.CarParams.from_bytes(raw)
  except Exception:
    pass
  return None


def main():
  try:
    run()
  except Exception:
    import traceback
    write_error(traceback.format_exc())
    raise


def run():
  sm = messaging.SubMaster(["modelV2", "carState", "selfdriveState", "radarState", "extrinsicsCalibration", "deviceState",
                            "narrowRoadCameraState", "pandaStates", "carParams", "longitudinalPlan", "lateralTorqueParameters",
                            "vehicleParameters", "carControl", "s20Mad", "lateralDelay"], ignore_alive=True)
  params = Params()
  info, t_info, phone_temp = {}, 0.0, (0.0, 0.0)
  settings, settings_vals, t_settings, seen_cmd = SettingsBridge(params, os.path.join(SHARE, "cmd")), {}, 0.0, None
  navi, t_navi, tpms = navi_status(), 0.0, None
  navi_map = NaviMap()  # g_blinker's map picture on the right (ShowMapboxMap / ShowRouteMapAlways)
  try:
    from s20.navi import params_extra
    params_extra.migrate()  # S20 settings now under g_blinker's names keep their values
  except Exception:
    pass
  write_settings_meta(settings)
  # selfdriveState timeout alerts, target steering angle, brake lights, phone battery (s20/ui/hud_extra.py)
  sd_watch, steer_target, chips, ctrl_state = SelfdriveWatch(), SteerTarget(), CanChips(), Latest("controlsState")
  plan_source = PlanSource()  # the OFF / ACC / LEAD / E2E chip
  batt, t_batt, t_car = battery(), time.monotonic(), -1e9
  view_from_calib = view_frame_from_device_frame.copy()
  tmp = OUT + ".tmp"
  last_write = 0.0
  marked = set()  # boot timing marks already written
  while True:
    sm.update(50)
    calib = sm["extrinsicsCalibration"]
    if sm.updated["extrinsicsCalibration"] and len(calib.rpyCalib) == 3:
      view_from_calib = view_frame_from_device_frame @ rot_from_euler(calib.rpyCalib)
    # the screen reads this at ~20 Hz: build it only then (sm.update returns on every message, ~100 times a second
    # while driving, and building it each time was a third of a CPU core)
    if time.monotonic() - last_write < 0.045:
      continue
    T = CAM.intrinsics @ view_from_calib
    z_off = calib.height[0] if len(calib.height) else HEIGHT_INIT

    m, cs, ss, rs = sm["modelV2"], sm["carState"], sm["selfdriveState"], sm["radarState"]
    if time.monotonic() - t_info > 5.0:
      info, t_info = offroad_info(params), time.monotonic()
      if not (sm.seen["deviceState"] and sm.alive["deviceState"]):  # demo mode: no hardwared, read the phone directly
        phone_temp = read_max()
    ds = sm["deviceState"]
    # settings screen of the app: apply its commands, report the values (like the comma 3X settings panels)
    settings.poll(engaged=ss.enabled)
    if time.monotonic() - t_settings > 1.0 or settings.last is not seen_cmd:  # right away after a command
      settings_vals, t_settings, seen_cmd = settings.values(), time.monotonic(), settings.last
      focus_file(FOCUS_FIXED)
    if time.monotonic() - t_navi > 0.5:
      navi, t_navi = navi_status(), time.monotonic()
      tpms = read_tpms()
    try:
      nmap = navi_map.update(_guide["root"], navi.get("road_limit", 0), settings_vals)
    except Exception:
      nmap = None
    if time.monotonic() - t_batt > 2.0:
      batt, t_batt = battery(), time.monotonic()
    cp = sm["carParams"]
    # alerts as g_blinker showed them (text, colour, size, sound, the ones it hid), and its speed camera / bump alert
    # when openpilot shows none (s20/ui/glb_alerts.py)
    g = present(ss.alertType, ss.alertText1, ss.alertText2, str(ss.alertStatus), str(ss.alertSize), str(ss.alertSound))
    alert_text, alert_status, alert_size, glb_sound = g[:2], g[2], g[3], g[4]
    # selfdrived silent while onroad (comma UI): "waiting to start", or the full-screen takeover while engaged
    now_m = time.monotonic()
    sd_alert = sd_watch.alert(bool(ds.started) and os.getenv("S20_MODE", "manager") != "demo", now_m,
                              sm.seen["selfdriveState"], sm.recv_time["selfdriveState"], ss.enabled)
    if sd_alert is not None:
      alert_text, alert_status, alert_size = sd_alert[:2], sd_alert[2], sd_alert[3]
    elif not (alert_text[0] or alert_text[1]):
      na = navi_alert(navi.get("cam"), (cs.vEgoCluster or cs.vEgo) * 3.6,
                      bool(sm.seen["carControl"] and sm["carControl"].longActive))
      if na:
        alert_text, alert_status, alert_size = (na, ""), "normal", "small"
    sound = alert_sound(sm)
    if sd_alert is None and sound == str(ss.alertSound):  # the alert's own sound (not selfdrived gone silent): g_blinker's
      sound = glb_sound
    model_alive = sm.seen["modelV2"] and sm.alive["modelV2"]
    pandas = [p for p in sm["pandaStates"] if str(p.pandaType) != "unknown"] if sm.seen["pandaStates"] and sm.alive["pandaStates"] else []
    out = {"t": time.time(), "w": CAM.width, "h": CAM.height, "frame": sm["narrowRoadCameraState"].frameId,
           "v_ego": cs.vEgoCluster or cs.vEgo, "v_cruise": cs.vCruiseCluster, "blink": [cs.leftBlinker, cs.rightBlinker],
           "steer": cs.steeringAngleDeg, "state": str(ss.state), "enabled": ss.enabled, "active": ss.active,
           "engageable": ss.engageable, "alert": list(alert_text), "alert_status": alert_status,
           "alert_type": sd_alert[4] if sd_alert is not None else str(ss.alertType),
           "alert_sound": sound, "alert_volume": int(settings_vals.get("S20AlertVolume", 80)),
           "alert_critical": bool(settings_vals.get("S20AlertCritical", 0)),
           "alert_warning": bool(settings_vals.get("S20AlertWarning", 0)),
           "calib": str(calib.calStatus) if sm.seen["extrinsicsCalibration"] else "none",
           "model_ok": sm.seen["modelV2"] and sm.alive["modelV2"], "lanes": [], "edges": [], "path": [], "lead": None,
           "cpu_temp": cpu_display(ds.cpuTempC) if len(ds.cpuTempC) else phone_temp[0],  # average of the cores
           "gpu_temp": max(ds.gpuTempC) if len(ds.gpuTempC) else phone_temp[1],
           "max_temp": ds.maxTempC if sm.seen["deviceState"] else max(phone_temp),
           # home screen (offroad) like the comma 3: started comes from hardwared (ignition), demo mode has only the model
           "mode": os.getenv("S20_MODE", "manager"), "started": ds.started, "onroad": bool(ds.started or model_alive),
           "thermal": str(ds.thermalStatus) if sm.seen["deviceState"] else "", "mem": ds.memoryUsagePercent if sm.seen["deviceState"] else -1,
           "free_space": round(ds.freeSpacePercent) if sm.seen["deviceState"] else -1, "panda": str(pandas[0].pandaType) if pandas else "",
           "ignition": any(p.ignitionLine or p.ignitionCan for p in pandas), **info, "navi": navi_out(navi, nmap, settings_vals), "battery": batt,
           "settings": {"values": settings_vals, "last": settings.last, "engaged": ss.enabled,
                        "has_long": bool(sm.seen["carParams"] and cp.openpilotLongitudinalControl),
                        "alpha_avail": bool(sm.seen["carParams"] and cp.alphaLongitudinalAvailable),
                        "car": cp.carFingerprint if sm.seen["carParams"] else "",
                        "car_last": "" if sm.seen["carParams"] else last_car(params),
                        **calib_info(params, calib if sm.seen["extrinsicsCalibration"] else None)}}
    lp, lpar = sm["longitudinalPlan"], sm["vehicleParameters"]
    tune = applied_tune(sm)
    flags = int(cp.flags) if sm.seen["carParams"] else 0
    onroad = out["onroad"]
    # the steering wheel: actual angle and the one controlsd aims for (desiredCurvature through the vehicle model)
    if sm.seen["carParams"]:
      steer_target.set_car(cp)
    elif steer_target.vm is None and now_m - t_car > 10.0:
      t_car = now_m
      stored = car_params_from_params(params)
      if stored is not None:
        with stored as scp:
          steer_target.set_car(scp)
    target = None
    ctrl = ctrl_state.get(messaging, now_m, 0.5) if onroad else None
    if ctrl is not None:
      vp_ok = sm.seen["vehicleParameters"]
      target = steer_target.angle(ctrl.desiredCurvature, cs.vEgo, lpar.stiffnessFactor if vp_ok else 1.0, tune["sr_live"],
                                  lpar.roll if vp_ok else 0.0, lpar.angleOffsetDeg if vp_ok else 0.0)
    if onroad:
      chips.poll(messaging, now_m)
    ltp = sm["lateralTorqueParameters"]
    out["hud"] = {
      # g_blinker EON screen (selfdrive/ui/qt/onroad.cc): path colour, plan source, gear, blind spots, device row, top line
      "accel": float(lp.accels[0]) if sm.seen["longitudinalPlan"] and len(lp.accels) else 0.0,
      "plan_src": str(lp.longitudinalPlanSource) if sm.seen["longitudinalPlan"] else "",
      # what the speed follows now, only while openpilot does the speed (carControl.longActive)
      "plan": plan_source.update(bool(sm.seen["carControl"] and sm.alive["carControl"] and sm["carControl"].longActive),
                                 str(lp.longitudinalPlanSource) if sm.seen["longitudinalPlan"] else "", time.monotonic()),
      "gear": str(cs.gearShifter), "bsm": [bool(cs.leftBlindspot), bool(cs.rightBlindspot)],
      "brake": bool(cs.brakePressed), "gas": bool(cs.gasPressed),
      # brake chip (pedal, or the brake lights from TCS13: also SCC braking), from openpilot's `can` (hud_extra.CanChips)
      "brake_lights": chips.brake_lights(now_m),
      "steer_target": round(target, 1) if target is not None else None,
      "cpu_use": round(float(np.mean(ds.cpuUsagePercent))) if len(ds.cpuUsagePercent) else 0,
      "alert_size": alert_size, "personality": ss.personality.raw,
      # g_blinker cruise gap 1..4 (MAD, card), 0: the personality's bars
      "gap": int(sm["s20Mad"].cruiseGap) if sm.seen["s20Mad"] and sm.alive["s20Mad"] else 0,
      # driving mode 1 ECO, 2 SAFE, 3 NORM, 4 FAST (s20/controls/drive_mode.py): card's, else the setting
      "drive_mode": int(sm["s20Mad"].driveMode) if sm.seen["s20Mad"] and sm.alive["s20Mad"] and sm["s20Mad"].driveMode
                    else int(settings_vals.get("S20DriveMode", 3)),
      "drive_auto": bool(sm.seen["s20Mad"] and sm.alive["s20Mad"] and sm["s20Mad"].driveModeAuto),  # auto mode on
      # what controlsd applies (s20/ui/tune_view.py), like g_blinker's top right
      "lt": [round(tune["laf"], 2), round(tune["friction"], 3)] if tune["laf"] > 0 else None,
      "sr": [round(tune["sr_base"], 2), round(max(tune["sr_live"], 0.0), 2)] if tune["sr_base"] > 0 else None,
      # bottom tuning line: AO paramsd angle offset (fast / average), SAD the steering delay controlsd uses (lagd or
      # SteerActuatorDelay), TP torqued's filtered LAF / friction + valid / used, LAD the car's long actuator delay
      "ao": [round(lpar.angleOffsetDeg, 2), round(lpar.angleOffsetAverageDeg, 2)] if sm.seen["vehicleParameters"] else None,
      "sad": round(tune["delay"], 3) if tune["delay"] >= 0 else None, "sad_custom": bool(tune.get("delay_custom")),
      "tp": [round(ltp.latAccelFactorFiltered, 2), round(ltp.frictionCoefficientFiltered, 3), bool(ltp.valid), bool(ltp.useParams)]
            if sm.seen["lateralTorqueParameters"] else None,
      "lad": round(cp.longitudinalActuatorDelay, 2) if sm.seen["carParams"] else None,
      "scc_bus": (2 if flags & 2 ** 15 else 0) if sm.seen["carParams"] and cp.brand == "hyundai" else -1,  # HyundaiFlags.CAMERA_SCC
      "long": bool(sm.seen["carParams"] and cp.openpilotLongitudinalControl),
      "lead1": None, "lead2": None, "vision_d": 0.0, "path_l": [], "path_r": [], "tpms": tpms,
    }
    if sm.seen["modelV2"] and len(m.position.x):
      path = np.array([m.position.x, m.position.y, m.position.z]).T
      max_x = float(np.clip(path[-1, 0], MIN_DIST, MAX_DIST))
      lead = rs.leadOne if sm.seen["radarState"] else None
      if lead is not None and lead.present:
        max_x = float(np.clip(lead.dRel * 2.0 - min(lead.dRel * 0.7, 10.0), 0.0, max_x))
      out["path"] = line_polygon(T, path, 0.9, z_off, max_x)
      # g_blinker draws the path as two bands (0-45 % and 55-100 % of its width) with a gap in the middle
      for key, side in (("path_l", -1), ("path_r", 1)):
        out["hud"][key] = line_polygon(T, path + np.array([0, side * 0.495, 0]), 0.405, z_off, max_x)
      if sm.seen["radarState"]:
        for key, ld in (("lead1", rs.leadOne), ("lead2", rs.leadTwo)):
          if ld.present:
            out["hud"][key] = lead_box(T, ld, path, z_off)
      if len(m.leadsV3) and m.leadsV3[0].prob > 0.5 and len(m.leadsV3[0].x):
        out["hud"]["vision_d"] = round(float(m.leadsV3[0].x[0]), 1)
      for i, ll in enumerate(m.laneLines):
        prob = float(m.laneLineProbs[i]) if i < len(m.laneLineProbs) else 0.0
        out["lanes"].append({"p": round(prob, 2), "poly": line_polygon(T, np.array([ll.x, ll.y, ll.z]).T, 0.025 * prob + 0.01, 0, MAX_DIST)})
      for i, re in enumerate(m.roadEdges):
        std = float(m.roadEdgeStds[i]) if i < len(m.roadEdgeStds) else 1.0
        out["edges"].append({"std": round(std, 2), "poly": line_polygon(T, np.array([re.x, re.y, re.z]).T, 0.025, 0, MAX_DIST)})
      if lead is not None and lead.present:
        idx = int(np.searchsorted(path[:, 0], lead.dRel).clip(0, len(path) - 1))
        p = project(T, np.array([[lead.dRel, -lead.yRel, path[idx, 2] + z_off]]))
        if len(p):
          out["lead"] = {"x": int(p[0, 0]), "y": int(p[0, 1]), "d": round(lead.dRel, 1), "v": round(lead.vRel, 1)}
    now = time.monotonic()
    if now - last_write >= 0.045:
      with open(tmp, "w") as f:
        json.dump(out, f, separators=(",", ":"))
      os.chmod(tmp, 0o644)
      os.replace(tmp, OUT)
      last_write = now
      # boot timing marks for `s20boottime` (seconds after the kernel started): first screen data, openpilot up
      for name, done in (("ui_first_write", True), ("openpilot_ready", bool(out.get("thermal")))):
        if done and name not in marked:
          marked.add(name)
          try:
            with open(os.path.join(os.path.dirname(OUT), "boot_marks"), "a") as m:
              m.write(f"{name} {time.clock_gettime(time.CLOCK_BOOTTIME):.2f}\n")
          except OSError:
            pass


if __name__ == "__main__":
  main()
