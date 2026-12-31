#!/usr/bin/env python3
"""
S20 HUD link: openpilot (오파, S20 FE) -> the HUD phone's Remote HUD app (S20 허드), the same way g_blinker's EON
fed its S9 (selfdrive/eon_cluster/remote_hud.py + remote_hud_s9.py, telemetry protocol v6), so the existing app
works unchanged:
  - UDP 7210: one JSON telemetry packet per tick (10 Hz; 2 Hz with EonClusterHudFps 0), broadcast until the app
    answers "HUD1", then unicast to it (with a 1 Hz broadcast probe once its acks stop for 1.5 s). "HUDNAV1 ..."
    replies are the app's nav-app button (NavSelectionSync) and set S20NaviApp.
    "HUDPRM1 ..." are its voice assistant's setting questions, answered "HUDPRM1R ..." (s20/hud/hud_voice.py).
  - TCP 7211 (server, the app connects): MAP1 / TBT1 / TBT2 / TBT3 / XRD1 / LANE / SIG1 picture frames
    (tag + >I length + payload) from the nav app's shared files; without them the app shows the driving scene and an
    empty map. The map is re-sent every 2.5 s (the app drops the link after 4 s of silence).
  - s20Gps in the unicast packets only: the S20's own GPS fix (gps_fields), for the HUD phone's nav app.
Inputs re-sourced from openpilot master: selfdriveState (enabled, alerts), carState, modelV2, radarState
(leadOne.present), longitudinalPlan, carControl, lateralTorqueParameters, vehicleParameters, deviceState,
the navigation guide / limiter files of s20navid / planner_hook, and s20tpmsd. Fields the master or this car does
not have are sent with the app's "unknown" values (-1 / -1000 / null). Every field is read defensively: a renamed
field shows as unknown instead of stopping the link. On only with S20Hud (settings -> 내비, default off).
"""
import base64, json, math, os, re, socket, struct, threading, time, uuid

from s20.navi import params_extra
from s20.util import write_json
from s20.ui.tune_view import applied_tune
from s20.ui.glb_alerts import words

PORT, MAP_PORT = 7210, 7211
SHM = os.getenv("S20_NAVI_DIR", "/dev/shm")
GUIDE_FILE, CTRL_FILE = os.path.join(SHM, "s20navi_guide.json"), os.path.join(SHM, "s20navi_ctrl.json")
TPMS_FILE, STATUS_FILE = os.path.join(SHM, "s20_tpms.json"), os.path.join(SHM, "s20hud.json")
ASSET_DIR = SHM
MAP_MAX_BYTES, OVERLAY_MAX_BYTES = 2 * 1024 * 1024, 512 * 1024
MAP_KEEPALIVE_S, ASSET_SEND_TIMEOUT_S = 2.5, 3.0
MAX_TELEMETRY_FPS, PAUSED_TELEMETRY_FPS = 10, 2
HUD_UNICAST_HOLD_S, HUD_PROBE_AFTER_S, HUD_PROBE_INTERVAL_S = 30.0, 1.5, 1.0
NAVI_MAX_AGE_MS, NAVI_GUIDANCE_MAX_AGE_MS, NAVI_FUTURE_TOLERANCE_MS = 35000, 3000, 5000
MAP_IDLE_JPEG = base64.b64decode(
  "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1xeXBkeFxlZ2P/2wBDARESEhgVGC8aGi9jQjhCY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAARCAACAAIDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDz+iiigD//2Q==")
REMOTE_LAYOUT = {  # g_blinker remote_hud.py: element offsets the app reads; rpmRedline for the DH 3.8
  "lightsDx": 0, "lightsDy": 0, "lightsScale": 1.0, "junctionDx": 0, "junctionDy": 0, "junctionScale": 1.0,
  "etaDx": 0, "etaDy": 0, "etaScale": 1.0, "systemDx": 0, "systemDy": 0, "systemScale": 1.0,
  "tbt1Dx": 0, "tbt1Dy": 0, "tbt1Scale": 1.0, "tbt2Dx": 0, "tbt2Dy": 0, "tbt2Scale": 1.0,
  "laneDx": 0, "laneDy": 0, "laneScale": 1.0, "rpmRedline": 6500,
}
# app settings riding in every packet: (packet key, param, default, min, max), as remote_hud_s9.py; the values live in
# params_extra.HUD_DEFAULTS (settings app / APM). The HUD always draws the navi layout (hudNaviLayout 1).
_PACKET_KEYS = ("Fps", "MapFps", "Brightness", "DayBrightness", "NightBrightness", "JpegQuality", "InfoBox",
                "Theme", "Orientation", "Mirror", "Language", "RadarInfo", "RoadZ", "NavRoute", "PitchDyn",
                "Guardrail", "Haze", "TmapIcon", "Junction")
HUD_PARAMS = tuple(("hud" + k, "EonClusterHud" + k, *params_extra.HUD_DEFAULTS["EonClusterHud" + k]) for k in _PACKET_KEYS)
_raw_cache: dict = {}


def raw_int(key, default, lo, hi):
  """A plain param file (any name, like APM writes it), cached for 1 s."""
  now = time.monotonic()
  c = _raw_cache.get(key)
  if c and now - c[0] < 1.0:
    return c[1]
  try:
    with open(os.path.join(params_extra.params_dir(), key)) as f:
      v = int(float(f.read().strip()))
  except (OSError, ValueError):
    v = default
  v = max(lo, min(hi, v))
  _raw_cache[key] = (now, v)
  return v


def raw_text(key):
  """a plain param file as text, cached for 1 s; "" when it is not there"""
  now = time.monotonic()
  c = _raw_cache.get(key)
  if c and now - c[0] < 1.0:
    return c[1]
  try:
    with open(os.path.join(params_extra.params_dir(), key)) as fh:
      v = fh.read().strip()
  except (OSError, ValueError):
    v = ""
  _raw_cache[key] = (now, v)
  return v


def f(obj, *names, default=None):
  """obj.a.b..., or default when a name is missing on this schema"""
  try:
    for n in names:
      obj = getattr(obj, n)
    return obj
  except Exception:
    return default


def fin(v, default=0.0):
  try:
    v = float(v)
    return v if math.isfinite(v) else default
  except (TypeError, ValueError):
    return default


def line_points(pos, limit=33, with_z=False, flip_y=True):
  """model points as [x, y_left(, z)]: the wire uses left-positive Y (hud_geometry.normalize_geometry)"""
  xs, ys = list(f(pos, "x", default=[]) or []), list(f(pos, "y", default=[]) or [])
  zs = list(f(pos, "z", default=[]) or []) if with_z else []
  n = min(len(xs), len(ys), limit)
  if n < 2:
    return []
  s = -1.0 if flip_y else 1.0
  if with_z and len(zs) >= n:
    return [[round(fin(xs[i]), 2), round(s * fin(ys[i]), 2), round(fin(zs[i]), 2)] for i in range(n)]
  return [[round(fin(xs[i]), 2), round(s * fin(ys[i]), 2)] for i in range(n)]


def model_lines(model, name, conf_name, conf_default, invert=False, preserve=False):
  lines, confs = list(f(model, name, default=[]) or []), list(f(model, conf_name, default=[]) or [])
  out = []
  for i in range(min(4, max(len(lines), len(confs)))):
    pts = line_points(lines[i]) if i < len(lines) else []
    c = confs[i] if i < len(confs) else conf_default
    if invert:
      c = 1.0 - fin(c, 1.0)
    c = round(max(0.0, min(1.0, fin(c, conf_default))), 2)
    if len(pts) < 2:
      if preserve:
        out.append({"p": [], "c": 0.0})
      continue
    out.append({"p": pts, "c": c})
  return out


def lead(rs, name):
  ld = f(rs, name)
  if not (f(ld, "present", default=False) or f(ld, "status", default=False)):  # the ROM: status
    return None
  return {"d": round(max(0.0, fin(f(ld, "dRel"))), 1), "y": round(fin(f(ld, "yRel")), 2),
          "v": round(fin(f(ld, "vRel")) * 3.6, 1), "a": round(fin(f(ld, "aLeadK")), 2),
          "src": "R" if f(ld, "radar", default=False) else "V",
          "p": round(max(0.0, min(1.0, fin(f(ld, "modelProb")))), 2)}


# the driving personality (selfdriveState.personality: 0 aggressive SPORT, 1 standard NORMAL, 2 relaxed ECO, the S20
# screen's button; the drive modes are taken out) on the HUD app's driving mode box (its colours 2 ECO green, 3 NORM
# grey, 4 FAST red; the text is drivingModeText)
PERSONALITY_HUD = {0: 4, 1: 3, 2: 2}
PERSONALITY_NAMES = {0: "SPORT", 1: "NORM", 2: "ECO"}  # NORM: NORMAL does not fit the HUD app's mode box (105 wide)


def gear(cs):
  v = str(f(cs, "gearShifter", default="") or "").split(".")[-1].lower()
  return {"park": "P", "reverse": "R", "neutral": "N", "drive": "D", "sport": "S", "low": "L", "brake": "B"}.get(v, "--")


# the auto turn control's texts are for the S20 screen only: the HUD shows its turn countdown in the alert's place
S20_ONLY_ALERTS = ("s20NooTurn/", "s20NooLaneChange/")


def alert(ss):
  if str(f(ss, "alertType", default="") or "").startswith(S20_ONLY_ALERTS):
    return None
  t1, t2 = str(f(ss, "alertText1", default="") or ""), str(f(ss, "alertText2", default="") or "")
  t1, t2 = words(str(f(ss, "alertType", default="") or ""), t1, t2)  # g_blinker's wording, as on the S20 screen
  size = str(f(ss, "alertSize", default=""))
  if not (t1 or t2) or "none" in size.lower():
    return None
  return {"text1": t1[:64], "text2": t2[:64], "status": str(f(ss, "alertStatus", default="")), "size": size}


def read_json(path):
  try:
    with open(path) as fh:
      return json.load(fh)
  except (OSError, ValueError):
    return None


def navigation_is_active(status, guide, remain_distance, guidance_live):
  """g_blinker remote_hud._navigation_is_active"""
  meaningful = False
  if isinstance(guide, dict):
    gd, gt = fin(guide.get("distance_m")), int(fin(guide.get("turn_type")))
    meaningful = gd > 0 or gt > 0 or bool(str(guide.get("main_text") or guide.get("road_name") or "").strip())
  if isinstance(status, dict) and "guidance_active" in status:
    return (status.get("guidance_active") is True and status.get("route_present", True) is not False
            and str(status.get("mode", "")).lower() != "idle" and (remain_distance > 0 or (guidance_live and meaningful)))
  inactive = False
  if isinstance(status, dict):
    for k in ("active", "is_active", "isActive", "navigating", "is_navigating", "isNavigating", "route_active", "routeActive"):
      if k in status and not bool(status.get(k)):
        inactive = True
    if str(status.get("state", status.get("status", "")) or "").lower() in ("idle", "inactive", "off", "stopped", "ended", "none"):
      inactive = True
  if inactive:
    return bool(guidance_live and meaningful)
  return remain_distance > 0 or bool(guidance_live and meaningful)


def navi_summary(state):
  """g_blinker remote_hud._read_navi_summary on the s20navid guide file (no map scene)"""
  if not isinstance(state, dict):
    return {}
  now_ms = int(time.time() * 1000)
  updated = int(fin(state.get("updated_at_ms")))
  if updated <= 0 or abs(now_ms - updated) > NAVI_MAX_AGE_MS:
    return {}
  route, guide = state.get("route") or {}, state.get("guidance_current") or {}
  vehicle, times = state.get("vehicle") or {}, state.get("stream_updated_at_ms") or {}
  g_at = int(fin(times.get("guidance_current", updated)))
  live = -NAVI_FUTURE_TOLERANCE_MS <= now_ms - g_at <= NAVI_GUIDANCE_MAX_AGE_MS
  remain = fin(route.get("remain_distance_m"))
  if not navigation_is_active(state.get("navigation_status") or {}, guide, remain, live):
    return {"active": False}
  out = {"active": True, "guidanceLive": bool(live), "turnType": int(fin(guide.get("turn_type"))),
         "turnDist": max(0, int(round(fin(guide.get("distance_m"))))), "remainTime": max(0, int(fin(route.get("remain_time_sec")))),
         "remainDist": max(0, int(round(remain))),
         "title": str(guide.get("main_text") or guide.get("road_name") or vehicle.get("road_name") or "")[:48]}
  nxt = state.get("guidance_next") or {}
  if nxt:
    nd = int(round(fin(nxt.get("display_distance_m", nxt.get("distance_m")), -1)))
    if nd >= 0:
      out["next"] = {"turnType": int(fin(nxt.get("turn_type"))), "turnDist": nd,
                     "title": str(nxt.get("main_text") or nxt.get("road_name") or "")[:48]}
  levels = route.get("congestion")
  if isinstance(levels, str):
    lv = "".join(c for c in levels[:200] if c in "0123")
    if lv:
      out["congestion"] = lv
  return out


def speed_fields(ctrl, guide_state):
  """camera / bump / section fields of the packet (remote_hud_s9._apply_naver_speed) from the navi limiter"""
  out = {"limit": 0, "camera": 0, "cameraDist": 0, "cameraSection": False, "cameraSectionAvg": 0,
         "cameraRear": False, "cameraRearHold": False, "bumpDist": 0}
  if isinstance(ctrl, dict) and time.time() - fin(ctrl.get("t")) < 2:
    out["limit"] = max(0, int(round(fin(ctrl.get("road_limit_kph")))))
    src, dist, lim = ctrl.get("source") or "", max(0, int(round(fin(ctrl.get("dist"))))), max(0, int(round(fin(ctrl.get("limit")))))
    if src == "bump":
      out["bumpDist"] = dist
    elif src == "cam":
      out.update(camera=lim, cameraDist=dist, cameraRear=bool(ctrl.get("rear")), cameraRearHold=bool(ctrl.get("rear_hold")))
    elif src in ("section", "boost"):
      out.update(camera=lim, cameraDist=dist, cameraSection=lim > 0 and dist > 0, cameraSectionAvg=max(0, int(round(fin(ctrl.get("section_avg"))))))
    return out
  # planner not running (offroad): the road limit straight from the guide file
  sp = (guide_state or {}).get("speed") if isinstance(guide_state, dict) else None
  if isinstance(sp, dict):
    out["limit"] = max(0, int(round(fin(sp.get("road_limit_kph")))))
  return out


class TripReport:
  """g_blinker trip_report.py (cluster_trip_report thresholds), reset when going onroad"""
  def __init__(self):
    self.onroad = None
    self.reset()

  def reset(self):
    self.last_t, self.duration_s, self.moving_s, self.distance_m, self.auto_distance_m = None, 0.0, 0.0, 0.0, 0.0
    self.max_speed_kph = self.max_accel = self.max_decel = 0.0
    self.events = {"hardAccel": [False, 0, -1e9], "hardBrake": [False, 0, -1e9], "hardCorner": [False, 0, -1e9]}

  def _event(self, key, t, trig, held):
    e = self.events[key]
    if trig and not e[0] and t - e[2] >= 1.5:
      e[0], e[1], e[2] = True, e[1] + 1, t
    elif not held:
      e[0] = False

  def update(self, t, onroad, speed, accel, enabled, curvature):
    if onroad and self.onroad is False:
      self.reset()
    self.onroad = onroad
    if not onroad:
      return
    speed, accel, curvature = max(0.0, fin(speed)), fin(accel), fin(curvature)
    if self.last_t is None or t <= self.last_t:
      self.last_t = t if self.last_t is None else self.last_t
      return
    dt = min(t - self.last_t, 0.5)
    self.last_t = t
    self.duration_s += dt
    self.distance_m += speed * dt
    if speed >= 0.3:
      self.moving_s += dt
      if enabled:
        self.auto_distance_m += speed * dt
    self.max_speed_kph, self.max_accel, self.max_decel = max(self.max_speed_kph, speed * 3.6), max(self.max_accel, accel), min(self.max_decel, accel)
    self._event("hardAccel", t, accel >= 2.5, accel >= 2.0)
    self._event("hardBrake", t, accel <= -3.0, accel <= -2.4)
    lat, fast = abs(speed * speed * curvature), speed >= 5.5
    self._event("hardCorner", t, fast and lat >= 3.0, fast and lat >= 2.4)

  def snapshot(self):
    return {"time": int(self.duration_s), "dist": round(self.distance_m),
            "avg": round(self.distance_m / self.moving_s * 3.6, 1) if self.moving_s > 0 else 0.0,
            "max": round(self.max_speed_kph, 1), "auto": round(self.auto_distance_m / self.distance_m * 100.0) if self.distance_m > 0 else 0,
            "maxAccel": round(self.max_accel, 2), "maxDecel": round(self.max_decel, 2),
            "hardAccel": self.events["hardAccel"][1], "hardBrake": self.events["hardBrake"][1], "hardCorner": self.events["hardCorner"][1]}


def add_blinker(pkt):
  """g_blinker: the Bluetooth remote's link / last command (s20/glb/bt_remote.py) and the ESP32 blinker's link / last
  tap (s20/glb/bcan_blinker.py) for the HUD app, and the remote's voice button (g_blinker remote_hud: voiceReq /
  voiceMode / voiceCall, the HUD app opens its voice assistant)"""
  try:
    from s20.glb.hud_remote import hud_status as remote_status, voice_is_call, voice_request
    from s20.glb.bcan_blinker_core import hud_status
    remote, blinker, voice = remote_status(), hud_status(), voice_request()
  except Exception:
    return
  if remote is not None:
    pkt["remote"] = remote
  if blinker is not None:
    pkt["blinker"] = blinker
  if voice is not None:
    pkt["voiceReq"], pkt["voiceMode"] = voice
    pkt["voiceCall"] = voice_is_call()


def add_cars(pkt, cars, marks, onroad, v_ego):
  """for 테슬라모드, who else is on the road (s20/hud/cars_link.py): "cars", and "k" (c car, t truck, m motorcycle) in the
  leads the camera knows too; "light", the lamps of the traffic light ahead, from the same program; and what is painted
  on the road (s20/hud/marks_link.py): "marks", "guides", "posts", "paint" and "sides". Each only with a Jetson set in 설정 > Jetlink and its switch
  there on (off by default); with nothing of a program wanted it ends within a second or two and the Jetson gets nothing to do."""
  try:
    jetson = onroad and bool(raw_text("JetlinkAddress"))
    want_cars, want_light, want_marks = (jetson and raw_int(key, 0, 0, 1) == 1 for key in
                                         ("HudJetsonCars", "HudJetsonLights", "HudJetsonMarks"))
    cars.keep(want_cars or want_light)
    marks.keep(want_marks)
    if want_cars:
      from s20.hud.cars_link import packet_fields
      leads = [pkt.get("lead"), pkt.get("lead2")]
      pkt["cars"], kinds = packet_fields(cars.latest(), leads, v_ego, edges=pkt.get("edges"))
      for one, kind in zip(leads, kinds, strict=True):
        if one is not None and kind is not None:
          one["k"] = kind
    if want_light:
      from s20.hud.cars_link import packet_light
      light = packet_light(cars.latest(), v_ego)
      if light is not None:
        pkt["light"] = light
    if want_marks:
      from s20.hud.cars_link import BUMPER, packet_fields
      from s20.hud.marks_link import REAL_POSTS, packet_guides, packet_marks, packet_paint, packet_posts, packet_sides
      told = marks.latest()
      pkt["marks"], pkt["guides"] = packet_marks(told), packet_guides(told)
      others = pkt["cars"] if want_cars else packet_fields(cars.latest(), [], v_ego)[0]
      there = [(one["x"], one["y"]) for one in others if one["k"] != "p"]
      there += [(lead["d"] + BUMPER, lead["y"]) for lead in (pkt.get("lead"), pkt.get("lead2")) if lead]
      pkt["posts"] = REAL_POSTS(packet_posts(told), there)
      sides = packet_sides(told)
      if sides is not None:
        pkt["sides"] = sides
      paint = packet_paint(told)
      if paint is not None:
        pkt["paint"] = paint
  except Exception as e:  # noqa: BLE001  the HUD keeps going without them
    print(f"remote_hud: cars: {e}", flush=True)


def battery_voltage(sm) -> float:
  """the car's 12 V as the panda measures it (peripheralState, mV; the DH has none on CAN), -1 unknown (g_blinker)"""
  try:
    if not sm.alive["peripheralState"]:
      return -1.0
    mv = fin(sm["peripheralState"].voltage)
  except Exception:  # noqa: BLE001
    return -1.0
  return round(mv / 1000.0, 1) if 5000.0 < mv < 20000.0 else -1.0


# g_blinker: the last position for the HUD's weather. Kept when the navi goes stale (weather is every 15 min, so an
# old position is fine); sent rounded to 2 decimals (about 1.1 km), never the exact GPS.
_WX_POS = {"lat": None, "lon": None, "area": ""}


def area_name(address):
  """g_blinker: the 읍·면·동 name from the nav app's vehicle.address. "경기도 오산시 궐동 123-4" -> "궐동", else ""."""
  if not isinstance(address, str):
    return ""
  for token in reversed(address.split()):
    if len(token) >= 2 and token[-1] in "읍면동" and not token[0].isdigit():
      return token
  return ""


def remember_weather_position(state):
  """g_blinker _remember_weather_position: only the coordinates of the guide file's vehicle stream, no age check"""
  vehicle = (state or {}).get("vehicle") if isinstance(state, dict) else None
  if not isinstance(vehicle, dict):
    return
  try:
    lat, lon = float(vehicle.get("lat")), float(vehicle.get("lon"))
  except (TypeError, ValueError):
    return
  if not (math.isfinite(lat) and math.isfinite(lon)) or (lat == 0.0 and lon == 0.0):
    return
  if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
    return
  _WX_POS["area"] = area_name(vehicle.get("address")) or _WX_POS["area"]
  _WX_POS["lat"], _WX_POS["lon"] = lat, lon


def wx_pos():
  """g_blinker: the low-precision position for the weather, or None"""
  lat, lon = _WX_POS["lat"], _WX_POS["lon"]
  if lat is None or lon is None:
    return None
  return [round(lat, 2), round(lon, 2)]


GPS_MAX_AGE_MS, GPS_OK_AGE_MS, GPS_OK_ACCURACY_M = 3000, 2000, 15.0


def noo_fields(sm, noo_on=None, set_kph=0.0):
  """the auto turn control for the HUD app's status line and turn popup (the app's field names), from modeld's
  s20Noo (s20/glb/modeld_hook.py fill_blinker_bridge): nooMode 1 while ATC is on (AutoTurnControl 1) and modeld
  sends the bridge (0: the app shows it off), atcMode 1 while ATC acts on a turn or lane change now, atcDirection the
  turn being steered (left negative), atcBlend 0, noo the lane change toward the route (dir), the reference's
  atcType (reason) and the driver's blinker against it (cancel); no lane counts. atcSpeed: the speed ATC slows to for
  the turn (gcMan desiredSpeed, source "atc"; speed only or steering and speed) while it is under the set speed,
  for the status line ("감속 25km/h"); absent otherwise."""
  out = {"atcMode": 0, "nooMode": 0, "atcBlend": 0.0, "atcDirection": 0, "noo": {}}
  if noo_on is None:
    noo_on = raw_int("AutoTurnControl", 0, 0, 1) == 1
  try:
    if not (noo_on and sm.seen["s20Noo"] and sm.alive["s20Noo"]):
      return out
    n = sm["s20Noo"]
    out["nooMode"] = 1
    out["noo"] = {"dir": 0, "cur": 0, "tgt": 0, "cam": 0, "map": 0, "reason": str(n.nooLaneChangeReason)[:24],
                  "cancel": bool(n.nooDriverCancel)}
    if n.active:
      out["atcMode"] = 1
      out["atcDirection"] = int(n.nooTurnDirection)
      out["noo"]["dir"] = int(n.nooLaneChangeDirection)
  except Exception:  # noqa: BLE001
    return {"atcMode": 0, "nooMode": 0, "atcBlend": 0.0, "atcDirection": 0, "noo": {}}
  try:
    if sm.seen["gcMan"] and sm.alive["gcMan"]:
      cm = sm["gcMan"]
      atc_kph = fin(f(cm, "desiredSpeed"))
      if str(f(cm, "desiredSource", default="")) == "atc" and 0 < atc_kph < 250 and atc_kph < fin(set_kph) - 0.5:
        out["atcSpeed"] = int(round(atc_kph))
  except Exception:  # noqa: BLE001
    pass
  return out


def gps_fields(sm, wall_ms=None, mono_ns=None):
  """The S20's own GPS fix (gpsLocationExternal from the ROM's GNSS bridge) for the HUD phone, which can give it to
  its nav app in place of the vehicle GPS. None when there is no fix or it is older than 3 s.
  ageMs: how long ago the fix was measured, on the S20's own clocks, so the two phones' clocks need not agree:
  the fix's UTC time against this phone's wall clock when that is plausible (from the publish time up to 2 s before
  it), else the time since the GNSS bridge published it. vEgo (m/s) and yawRate (rad/s, left positive, controlsd's
  measured curvature * speed, turned round) let the HUD phone carry the fix forward between fixes. ok: fresh (2 s) and at most
  15 m accuracy; when not ok the HUD phone keeps the vehicle GPS."""
  try:
    if not sm.seen["gpsLocationExternal"]:
      return None
    g = sm["gpsLocationExternal"]
    lat, lon = fin(f(g, "latitude"), math.nan), fin(f(g, "longitude"), math.nan)
    if not (math.isfinite(lat) and math.isfinite(lon)) or (lat == 0.0 and lon == 0.0) or abs(lat) > 90 or abs(lon) > 180:
      return None
    wall_ms = time.time() * 1000.0 if wall_ms is None else wall_ms
    mono_ns = time.monotonic_ns() if mono_ns is None else mono_ns
    log_mono = getattr(sm, "logMonoTime", None)
    published = fin(log_mono["gpsLocationExternal"]) if log_mono is not None else 0.0
    since_publish = (mono_ns - published) / 1e6 if published > 0 else math.nan
    since_fix = wall_ms - fin(f(g, "unixTimestampMillis"))
    if math.isfinite(since_publish):
      age = since_fix if since_publish <= since_fix <= since_publish + 2000.0 else since_publish
    else:
      age = since_fix
    if not math.isfinite(age) or age < 0 or age > GPS_MAX_AGE_MS:
      return None
    acc = fin(f(g, "horizontalAccuracy"), -1.0)
    cs, ctl = sm["carState"], sm["controlsState"]
    v_ego = fin(f(cs, "vEgo"))
    return {
      "lat": round(lat, 7), "lon": round(lon, 7), "acc": round(acc, 1),
      "speed": round(fin(f(g, "speed")), 2), "speedAcc": round(fin(f(g, "speedAccuracy")), 2),
      "bearing": round(fin(f(g, "bearingDeg")), 1), "bearingAcc": round(fin(f(g, "bearingAccuracyDeg"), 180.0), 1),
      "alt": round(fin(f(g, "altitude")), 1), "sats": int(fin(f(g, "satelliteCount"))),
      "ageMs": int(round(age)), "vEgo": round(v_ego, 2),
      "yawRate": round(-fin(f(ctl, "curvature")) * v_ego, 4),  # controlsState.curvature: right positive
      "ok": age <= GPS_OK_AGE_MS and 0.0 < acc <= GPS_OK_ACCURACY_M,
    }
  except Exception:  # noqa: BLE001  optional: no GPS field rather than no HUD
    return None


CURVE = "커브"  # the HUD app writes the reason as it comes
# the nav limiter's reasons as on the S20 screen (glb_hud.cc), "구간" for short: four letters would touch "SET" beside them
REASONS = {"cam": "카메라", "section": "구간", "bump": "방지턱", "route": CURVE, "noo": "회전"}


def slowdown(ctrl, lp, cs, set_kph, lead_seen=False):
  """the speed applied under the set speed and why, as the S20 screen shows it (the reference HUD): the lowest of the
  nav limiter's apply_kph / apply_source (planner_hook, REASONS), the model's speed for a curve
  (longitudinalPlan.curveSpeedKph, "커브"), a stop for a light (longitudinalPlan.signalStopGo, "신호", 0 km/h) and
  carState.exState.applyMaxSpeed ("커브" when the curve lowered it, "LEAD" with a lead ahead)
  -> (km/h, source, curve family) or None"""
  if not 0 < set_kph < 255:  # 255: cruise off (the stock max speed keeps its last value)
    return None
  slows = []
  if (isinstance(ctrl, dict) and time.time() - fin(ctrl.get("t")) < 2 and ctrl.get("apply_source") and
      ctrl.get("apply_kph") is not None):
    src = str(ctrl.get("apply_source"))
    slows.append((fin(ctrl.get("apply_kph")), REASONS.get(src, src[:8])))
  if lp is not None and fin(f(lp, "curveSpeedKph")) > 0.5:
    slows.append((fin(f(lp, "curveSpeedKph")), CURVE))
  if lp is not None and int(fin(f(lp, "signalStopGo", default=0))) == 1:
    return 0, "신호", False  # an HUD app from before this shows nothing for 0
  apply_max = fin(f(cs, "exState", "applyMaxSpeed"))
  if apply_max > 0.5:
    slows.append((apply_max, CURVE if f(cs, "exState", "curveLimited", default=False) else "LEAD" if lead_seen else "apply"))
  slows = [s for s in slows if 0 < s[0] < set_kph - 0.5]
  if not slows:
    return None
  kph, src = min(slows, key=lambda s: s[0])
  return int(round(kph)), src, src == CURVE


def build_packet(sm, guide_state, ctrl, tpms, trip, nav_app):
  cs, ss, m, rs = sm["carState"], sm["selfdriveState"], sm["modelV2"], sm["radarState"]
  ds, lp, cc = sm["deviceState"], sm["longitudinalPlan"], sm["carControl"]
  ctl = sm["controlsState"]
  tune = applied_tune(sm)
  model_ok = bool(sm.seen["modelV2"] and sm.alive["modelV2"])
  car_ok = bool(sm.seen["carState"] and sm.alive["carState"])
  v_ego = fin(f(cs, "vEgoCluster")) or fin(f(cs, "vEgo"))
  cpu = list(f(ds, "cpuUsagePercent", default=[]) or [])
  temps = list(f(ds, "cpuTempC", default=[]) or [])
  enabled = bool(f(ss, "enabled", default=False))
  set_kph = fin(f(cs, "vCruiseCluster"))
  try:  # g_blinker cruise gap 1..4 / the driving mode 1..4 with MAD (card's s20Mad)
    mad_gap = int(sm["s20Mad"].cruiseGap) if sm.alive["s20Mad"] else 0
    mad_mode = int(sm["s20Mad"].driveMode) if sm.alive["s20Mad"] else 0
  except Exception:  # noqa: BLE001
    mad_gap = mad_mode = 0
  # the gap the planner follows (the distance button's), as the S20 screen draws it:
  # longitudinalPlan.autoGap; cruiseState.leadDistanceBars before the plan comes
  bars = int(fin(f(cs, "cruiseState", "leadDistanceBars", default=0)))
  lp_ok = bool(sm.seen["longitudinalPlan"])
  plan_gap = int(fin(f(lp, "autoGap", default=0))) if lp_ok else 0
  personality = int(fin(f(ss, "personality", "raw", default=1), 1))
  personality = personality if personality in PERSONALITY_HUD else 1
  gap_shown = plan_gap if 1 <= plan_gap <= 4 else bars if 1 <= bars <= 4 else 3  # the default gap
  lane_lines = model_lines(m, "laneLines", "laneLineProbs", 0.0, preserve=True)
  lane_w = 3.5
  ll = list(f(m, "laneLines", default=[]) or [])
  if len(ll) >= 3 and len(f(ll[1], "y", default=[]) or []) and len(f(ll[2], "y", default=[]) or []):
    w = fin(ll[2].y[0]) - fin(ll[1].y[0])
    lane_w = round(w, 2) if 2.0 <= w <= 5.0 else 3.5
  orient_y = list(f(m, "orientation", "y", default=[]) or [])
  pkt = {
    "t": int(time.time() * 1000),
    "drivingValid": model_ok, "speedValid": car_ok or model_ok, "worldValid": model_ok,
    "speed": int(round(v_ego * 3.6)), "set": int(round(set_kph)) if 0 < set_kph < 255 else 0,
    "enabled": enabled, "gear": gear(cs), "gearStep": int(fin(f(cs, "exState", "gearStep", default=0))), "gap": mad_gap or gap_shown,
    "drivingMode": mad_mode or PERSONALITY_HUD[personality],  # the HUD app's 1 SAFE, 2 ECO, 3 NORM, 4 FAST
    # the HUD app shows this Korean drive mode name when present (older apps keep the English label)
    "drivingModeText": "" if mad_mode else PERSONALITY_NAMES[personality],
    "e2eReason": 0,
    # g_blinker: the applied torque tune (learned once controlsd takes it, else the car's), applied steer ratio
    "latAccelFactor": round(fin(tune["laf"], -1), 3),
    "latFriction": round(fin(tune["friction"], -1), 3),
    "steerOut": round(fin(f(ctl, "lateralControlState", "torqueState", "output"), -1), 3),
    "steerRatio": round(fin(tune["sr_live"], -1), 2),
    "leftBsd": bool(f(cs, "leftBlindspot", default=False)), "rightBsd": bool(f(cs, "rightBlindspot", default=False)),
    "steer": round(fin(f(cs, "steeringAngleDeg")), 1),
    "accel": round(fin(f(cc, "actuators", "accel")), 2) if sm.seen["carControl"] else None,
    "planAccel": round(fin(lp.accels[0]), 2) if sm.seen["longitudinalPlan"] and len(f(lp, "accels", default=[]) or []) else None,
    "desiredDistance": 0,
    "cpu": int(sum(cpu) / len(cpu)) if cpu else 0, "temp": round(sum(temps) / len(temps), 1) if temps else 0.0,
    "leftBlinker": bool(f(cs, "leftBlinker", default=False)), "rightBlinker": bool(f(cs, "rightBlinker", default=False)),
    "brakeLights": bool(f(cs, "brakePressed", default=False)), "lowBeam": False, "highBeam": False, "frontFog": False,
    "wiperMode": 0, "seatbeltUnlatched": bool(f(cs, "seatbeltUnlatched", default=False)),
    "doors": {k: False for k in ("fl", "fr", "rl", "rr", "trunk", "hood")}, "windows": {k: False for k in ("fl", "fr", "rl", "rr")},
    "parkingBrake": False, "engineWarning": False, "airbagWarning": False, "batteryWarning": False, "oilPressureWarning": False,
    # the wheel's colour as g_blinker: red on an MDPS fault (its steerTempUnavailableSilent event: torque requested,
    # the MDPS not taking it for 0.5 s = s20MdpsNotSteering); steerFaultTemporary stays False as there
    "absWarning": False, "steerFaultTemporary": False,
    "steerFaultPermanent": bool(f(cs, "steerFaultPermanent", default=False) or f(cs, "s20MdpsNotSteering", default=False)
                                or f(cs, "steerFaultTemporary", default=False)),
    "stockFcw": bool(f(cs, "stockFcw", default=False)),
    "stockAeb": bool(f(cs, "stockAeb", default=False)), "aebSystemFault": False, "blindSpotSystemFault": False, "lowFuelWarning": False,
    "batteryVoltage": battery_voltage(sm), "parkingSensors": {"valid": False},
    "outsideTemp": -1000, "distanceToEmpty": -1, "odometer": -1, "fuelLevel": -1, "rpm": -1,
    "tpms": {k: (tpms[i] if tpms else -1) for i, k in enumerate(("fl", "fr", "rl", "rr"))},
    **noo_fields(sm, set_kph=set_kph), "pathOffset": 0.0,
    "pitch": round(fin(orient_y[0]), 4) if orient_y else 0.0,
    "calibPitch": round(max(-0.15, min(0.15, fin(f(sm["extrinsicsCalibration"], "rpyCalib", default=[0, 0, 0])[1])
                                       + math.radians(raw_int("EonClusterHudViewPitch", 0, -50, 50) * 0.1))), 4)
                  if len(f(sm["extrinsicsCalibration"], "rpyCalib", default=[]) or []) == 3 else 0.0,
    "laneWidth": lane_w, "lanePosition": {"n": 0, "cur": 0, "confidence": 0.0},
    "alert": alert(ss),
    "navi": navi_summary(guide_state),
    "path": line_points(f(m, "position"), with_z=True),
    "lanes": lane_lines, "edges": model_lines(m, "roadEdges", "roadEdgeStds", 1.0, invert=True),
    "lead": lead(rs, "leadOne"), "lead2": lead(rs, "leadTwo"),
    "layout": REMOTE_LAYOUT, "learn": [], "gearAnim": 0, "hudLateralFrame": "left",
    "hudPathFlip": raw_int("EonClusterHudPathFlip", 0, 0, 1), "hudNavApp": nav_app,
  }
  pkt["system"] = {"cpu": pkt["cpu"], "temp": pkt["temp"], "engineTemp": None, "coolantTemp": None}
  remember_weather_position(guide_state)  # g_blinker: the HUD's weather (navi mode's weather box, 읍·면·동 on top)
  pkt["wxPos"], pkt["wxArea"] = wx_pos(), _WX_POS["area"]
  pkt.update(speed_fields(ctrl, guide_state))
  slow = slowdown(ctrl, lp if sm.seen["longitudinalPlan"] else None, cs, set_kph, bool(f(rs, "leadOne", "status", default=False)))
  if slow is not None:
    pkt["applySpeed"], pkt["applySource"], pkt["applyCurve"] = slow
  for key, param, d, lo, hi in HUD_PARAMS:
    pkt[key] = raw_int(param, d, lo, hi)
  pkt["hudNaviLayout"] = 1  # an HUD app from before the driving layout was removed still reads it
  trip.update(time.monotonic(), bool(f(ds, "started", default=False)), fin(f(cs, "vEgo")), fin(f(cs, "aEgo")), enabled,
              fin(f(ctl, "curvature")))
  pkt["trip"] = trip.snapshot()
  return pkt


class NavSelectionSync:
  """the HUD app's nav buttons ("HUDNAV1 <session> <request> <app>") -> S20NaviApp; g_blinker nav_selection.py"""
  def __init__(self):
    self.session, self.ack, self.applied = uuid.uuid4().hex, "", {}
    self.last = params_extra.get_int("S20NaviAppLast")

  def selected(self, guide_source):
    """4 (any): the app that is sending; while none is, the one used last: the HUD app opens what it is told and closes the others"""
    v = params_extra.get_int("S20NaviApp")
    if v == 4:
      v = {"tmap": 1, "naver": 2, "kakao": 3}.get(guide_source or "", self.last)
    if v != 0 and v != self.last:
      self.last = v
      try:
        params_extra.put_int("S20NaviAppLast", v)
      except OSError:
        pass
    return v

  def receive(self, data, address):
    if address[1] != PORT or len(data) > 128:
      return False
    try:
      kind, session, request, app = data.decode("ascii").split(" ")
    except (UnicodeDecodeError, ValueError):
      return False
    if (kind != "HUDNAV1" or session != self.session or app not in ("0", "1", "2", "3") or len(request) != 32
        or any(c not in "0123456789abcdef" for c in request)):
      return False
    if request not in self.applied:
      try:
        params_extra.put_int("S20NaviApp", int(app))
      except OSError:
        return False
      if len(self.applied) >= 32:
        del self.applied[next(iter(self.applied))]
      self.applied[request] = app
    elif self.applied[request] != app:
      return False
    self.ack = request
    return True

  def telemetry(self, guide_source):
    return {"hudNavSession": self.session, "hudNavRequestAck": self.ack, "hudNavApp": self.selected(guide_source)}


class MapFrameServer:
  """TCP 7211: forward the nav app's own compressed pictures without decoding (g_blinker MapFrameServer)"""
  ASSETS = ((b"MAP1", "gc_navi_map.jpg", MAP_MAX_BYTES, MAP_IDLE_JPEG),
            (b"TBT1", "gc_navi_tbt_current_full.png", OVERLAY_MAX_BYTES, b""),
            (b"TBT2", "gc_navi_tbt_next.png", OVERLAY_MAX_BYTES, b""),
            (b"TBT3", "gc_navi_tbt_current_compact.png", OVERLAY_MAX_BYTES, b""),
            (b"XRD1", "gc_navi_crossroad.png", OVERLAY_MAX_BYTES, b""),
            (b"LANE", "gc_navi_lane_bottom.png", OVERLAY_MAX_BYTES, b""),
            (b"SIG1", "gc_navi_traffic_signal.png", OVERLAY_MAX_BYTES, b""))

  def __init__(self, port=MAP_PORT):
    self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.listener.bind(("0.0.0.0", port))
    self.listener.listen(1)
    self.listener.setblocking(False)
    self.client, self.signatures = None, {}
    self.cached = {tag: fb for tag, _, _, fb in self.ASSETS}
    self.pending = {tag for tag, _, _, _ in self.ASSETS}
    self.last_send, self.poll_interval, self.next_poll = 0.0, 0.2, 0.0

  def drop(self):
    if self.client is not None:
      try:
        self.client.close()
      except OSError:
        pass
    self.client, self.last_send = None, 0.0
    self.pending = {tag for tag, _, _, _ in self.ASSETS}

  @staticmethod
  def valid(data):
    if not data:
      return False
    return data.endswith(b"\xff\xd9") if data.startswith(b"\xff\xd8") else data.startswith(b"\x89PNG\r\n\x1a\n")

  def refresh(self, tag, name, maximum, fallback):
    path = os.path.join(ASSET_DIR, name)
    try:
      st = os.stat(path)
    except OSError:
      if self.signatures.get(tag) is not None or self.cached.get(tag, fallback) != fallback:
        self.signatures[tag], self.cached[tag] = None, fallback
        self.pending.add(tag)
      return
    sig = (st.st_mtime_ns, st.st_size)
    if sig == self.signatures.get(tag) or st.st_size <= 4 or st.st_size > maximum:
      return
    try:
      with open(path, "rb") as fh:
        data = fh.read()
    except OSError:
      return
    if self.valid(data):
      self.signatures[tag], self.cached[tag] = sig, data
      self.pending.add(tag)

  def poll(self):
    now = time.monotonic()
    if now < self.next_poll:
      return
    self.next_poll += self.poll_interval
    if self.next_poll <= now:
      self.next_poll = now + self.poll_interval
    if self.client is None:
      try:
        self.client, _ = self.listener.accept()
        self.client.settimeout(ASSET_SEND_TIMEOUT_S)
        self.last_send, self.pending = 0.0, {tag for tag, _, _, _ in self.ASSETS}
      except BlockingIOError:
        return
    for a in self.ASSETS:
      self.refresh(*a)
    if now - self.last_send >= MAP_KEEPALIVE_S:
      self.pending.add(b"MAP1")
    if not self.pending:
      return
    try:
      for tag, _, _, _ in self.ASSETS:
        if tag in self.pending:
          payload = self.cached.get(tag, b"")
          self.client.sendall(tag + struct.pack(">I", len(payload)) + payload)
      self.pending.clear()
      self.last_send = now
    except OSError:
      self.drop()

  def run(self, running, active, lock):
    while running[0]:
      if active[0]:
        try:
          with lock:
            if active[0]:
              self.poll()
        except Exception as e:
          print(f"s20hud: asset forward failed: {e}", flush=True)
          with lock:
            self.drop()
          time.sleep(0.25)
      time.sleep(0.01)


GPS_REPORT = re.compile(rb"GPSLsrc=(-?\d{1,2}) pred=[01] acc=(-?\d{1,5}\.\d) ")
GPS_REPORT_FILE = os.path.join(SHM, "s20hud_gps.json")


def gps_report(data):
  """the HUD app's line, once a second, on the GPS its nav app is given: {"src", "acc" (m)}, None for anything else.
  The S20's screen shows the vehicle's (glb_hud.cc)"""
  m = GPS_REPORT.match(data)
  return {"src": int(m[1]), "acc": float(m[2])} if m else None


def write_status(connected, ip):
  write_json(STATUS_FILE, {"t": time.time(), "connected": connected, "ip": ip or ""})


def main(target=None, sm=None, map_port=MAP_PORT, max_loops=None, cluster=None):
  """target: send to this address instead of broadcast (tests); cluster: the car's cluster info (cluster_can)"""
  if sm is None:
    try:  # the DH's cluster information from the car's CAN (doors, lamps, fuel, rpm, ...), g_blinker carstate fields
      from s20.hud.cluster_can import ClusterCan
      cluster = ClusterCan()
    except Exception as e:  # noqa: BLE001
      print(f"remote_hud: no cluster CAN ({e})", flush=True)
    from s20.compat import SubMaster
    sm = SubMaster(["carState", "carControl", "controlsState", "selfdriveState", "deviceState", "modelV2",
                              "radarState", "longitudinalPlan", "extrinsicsCalibration", "lateralTorqueParameters",
                              "vehicleParameters", "carParams", "s20Mad", "peripheralState", "gpsLocationExternal",
                              "s20Noo", "gcMan"],
                   ignore_alive=True)
  sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
  sock.setblocking(False)
  bcast = target or "255.255.255.255"
  running, active, lock = [True], [False], threading.Lock()
  maps = MapFrameServer(map_port)
  threading.Thread(target=maps.run, args=(running, active, lock), daemon=True).start()
  nav, trip = NavSelectionSync(), TripReport()
  from s20.hud.hud_voice import HudVoice
  hud_voice = HudVoice()  # the HUD app's voice assistant asks about settings (s20/hud/hud_voice.py)
  from s20.hud.cars_link import Helper
  from s20.hud.marks_link import MARKS_FILE
  # by a Jetson when there is one: the cars and people around (s20/hud/cars_link.py), what is painted on the road (marks_link.py)
  cars, marks = Helper(), Helper("s20.hud.marks_link", MARKS_FILE)
  from s20.hud.map_file import Keeper
  roads = Keeper()  # and the road map that tells it where other roads go off, fetched once
  last_ack, hud_ip, next_probe, last_status, loops = 0.0, None, 0.0, 0.0, 0
  send_error = None  # last send error printed: the same one (no hotspot: 'Network is unreachable') once, not 10/s
  while running[0]:
    start = time.monotonic()
    if not params_extra.get_int("S20Hud"):
      active[0] = False
      cars.keep(False)
      marks.keep(False)
      roads.keep(False)
      with lock:
        maps.drop()
      last_ack, hud_ip = 0.0, None
      write_status(False, None)
      time.sleep(0.5)
      continue
    active[0] = True
    fps = raw_int("EonClusterHudFps", 10, 0, 15)
    fps = PAUSED_TELEMETRY_FPS if fps == 0 else min(MAX_TELEMETRY_FPS, fps)
    maps.poll_interval = 1.0 / fps
    sm.update(0)
    try:
      guide = read_json(GUIDE_FILE)
      tp = read_json(TPMS_FILE)
      tpms = tp["psi"] if isinstance(tp, dict) and time.time() - fin(tp.get("t")) < 5 else None
      pkt = build_packet(sm, guide, read_json(CTRL_FILE), tpms, trip, nav.selected((guide or {}).get("source")))
      if cluster is not None:
        try:
          from s20.hud.cluster_can import merge
          cluster.poll()
          merge(pkt, cluster.fields())
        except Exception as e:  # noqa: BLE001  the cluster info is optional, the HUD keeps going without it
          print(f"remote_hud: cluster CAN error ({e})", flush=True)
          cluster = None
      add_blinker(pkt)
      add_cars(pkt, cars, marks, bool(f(sm["deviceState"], "started", default=False)), fin(f(sm["carState"], "vEgo")))
      roads.keep(bool(raw_text("JetlinkAddress")) and raw_int("HudJetsonMarks", 0, 0, 1) == 1)
      pkt.update(nav.telemetry((guide or {}).get("source")))
      since = time.monotonic() - last_ack
      unicast = hud_ip is not None and since < HUD_UNICAST_HOLD_S
      # the S20's GPS position only to the HUD phone that answered, never in a broadcast
      pkt["s20Gps"] = gps_fields(sm) if unicast else None
      data = json.dumps(pkt, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
      sock.sendto(data, (hud_ip if unicast else bcast, PORT))
      if unicast and since >= HUD_PROBE_AFTER_S and start >= next_probe:
        if pkt["s20Gps"] is not None:  # the broadcast probe without the position
          pkt["s20Gps"] = None
          data = json.dumps(pkt, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        sock.sendto(data, (bcast, PORT))
        next_probe = start + HUD_PROBE_INTERVAL_S
      for _ in range(64):
        try:
          reply, addr = sock.recvfrom(2048)
        except (BlockingIOError, OSError):
          break
        if reply == b"HUD1":
          last_ack, hud_ip = time.monotonic(), addr[0]
        elif nav.receive(reply, addr):
          last_ack = time.monotonic()
        elif reply.startswith(b"GPSL"):
          report = gps_report(reply) if hud_ip is not None and addr[0] == hud_ip else None
          if report is not None:
            write_json(GPS_REPORT_FILE, report)
        elif reply.startswith(b"HUDPRM1 "):
          answer = hud_voice.answer(reply, hud_ip is not None and addr[0] == hud_ip)
          if answer is not None:
            sock.sendto(answer, addr)
      if send_error is not None:
        print("s20hud: sending again", flush=True)
        send_error = None
    except Exception as e:
      if str(e) != send_error:
        print(f"s20hud: send failed: {e} (shown once until it sends again)", flush=True)
        send_error = str(e)
    if start - last_status >= 1.0:
      last_status = start
      write_status(time.monotonic() - last_ack < 2.0, hud_ip)
    loops += 1
    if max_loops is not None and loops >= max_loops:
      running[0] = False
      break
    remaining = 1.0 / fps - (time.monotonic() - start)
    if remaining > 0:
      time.sleep(remaining)
  cars.keep(False)
  marks.keep(False)
  roads.keep(False)
  maps.drop()
  maps.listener.close()
  sock.close()


if __name__ == "__main__":
  main()
