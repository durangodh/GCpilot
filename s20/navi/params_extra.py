"""Settings openpilot's Params does not know (navigation speed control etc.), kept as plain files in the params
directory like any param, so APM (`echo > /data/params/d/<name>`) and the S20 settings app can set them. Each must also
be a PERSISTENT key in openpilot/common/params_keys.h, or manager's clear_all deletes it. Names follow g_blinker where the setting came from there."""
import os

DEFAULTS = {
  "S20NaviApp": 4,                   # nav app accepted: 0 none, 1 TMAP, 2 NAVER, 3 Kakao, 4 any (the one sending)
  "S20NaviSpeedCtrl": 1,             # slow down for speed cameras / bumps / section enforcement (openpilot long only)
  "AutoNaviSpeedCtrlEnd": 5,         # s before a camera to be at its limit (3..20); 7 until 2026-12-12
  "AutoNaviSpeedBumpTime": 1,        # s before a speed bump to be at the bump speed (>= 2 used)
  "AutoNaviSpeedBumpSpeed": 35,      # km/h over a speed bump
  "AutoNaviSpeedSafetyFactor": 105,  # % of the camera / section limit aimed at
  "AutoNaviSectionBoost": 10,        # km/h allowed above the section limit while the average is low (0 off)
  "AutoNaviSpeedDecelRate": 40,      # deceleration toward a camera, 0.01 m/s^2; 80 until 2026-12-12
  "AutoNaviSpeedReleaseDist": 0,     # m before a camera where its limit stops (0: at the camera)
  "S20Hud": 0,                       # send openpilot's data to the S20 HUD phone's Remote HUD app (s20/hud)
  # stock HUD turn-by-turn over M-CAN (s20/hud/mcan_hud.py, g_blinker McanHud*); McanHudTbt needs a drive restart
  "McanHudTbt": 0, "McanHudClock": 1, "McanHudEta": 1, "McanHudSignalTime": 1, "McanHudLeadGo": 1,
  "McanHudCameraText": 1, "McanHudSignalStopGo": 1,
}
# g_blinker's lane change / NOO / remote / ESP32 blinker settings (s20/glb), names, defaults and ranges as g_blinker
GLB_DEFAULTS = {
  "LaneChangeEnabled": (1, 0, 1), "AutoLaneChangeEnabled": (0, 0, 1), "AutoLaneChangeTimer": (3, 0, 5),
  "AutoLaneChangeSpeed": (50, 0, 100), "LaneChangeNeedTorque": (0, -1, 1),
  "NavigationOnOpenpilot": (0, 0, 1), "NooMode": (0, 0, 3), "NooLaneChangeSpeed": (30, 10, 60), "NooTurnPocket": (1, 0, 1),
  "NooHighwayPrepare": (1000, 0, 2000), "NooLaneChangeDelay": (10, 0, 30), "RemoteLaneChangeDelay": (10, 0, 30),
  "BtRemoteEnabled": (0, 0, 1), "CruiseButtonLongDelay": (40, 30, 150),
  "DhBcanBlinker": (0, 0, 1), "DhBcanBlinkerCancel": (0, 0, 1), "DhBcanBlinkerHold": (0, 0, 1),
  # NOO turn decel / route curve decel (s20/glb/noo_speed.py)
  "NooTurnSpeed": (30, 20, 60), "NooTurnEndTime": (6, 2, 12), "NooTurnDecel": (75, 30, 150),
  "MapTurnSpeedFactor": (90, 50, 150), "AutoCurveSpeedLowerLimit": (30, 5, 80),
  "AutoCurveSpeedDecelRate": (0, 0, 300),
  # g_blinker's UI panel: the nav app's map image on the right of the driving screen (near a NOO turn, or the whole
  # route with ShowRouteMapAlways; s20/ui/navi_map.py), the gear popup when the gear changes (screen app only)
  "ShowMapboxMap": (1, 0, 1), "ShowRouteMapAlways": (0, 0, 1), "ShowGearAnimation": (1, 0, 1),
  # pre-emptive overtake (s20/glb/auto_overtake.py): lead slower than the set speed by this many km/h (0 off),
  # start on the driver's nudge (0) or by itself (1), back to the right after passing, lowest speed (km/h)
  "S20OvertakeSpeed": (0, 0, 40), "S20OvertakeStart": (0, 0, 1), "S20OvertakeReturn": (1, 0, 1),
  "S20OvertakeMinSpeed": (60, 30, 100),
  # g_blinker's Cruise panel (CruiseHelper; s20/controls/cruise_resume.py), names / defaults / ranges as g_blinker.
  # CruiseButtonLongDelay (above) and AutoNaviSpeedSafetyFactor (DEFAULTS) are in it too
  "AutoGasTokSpeed": (30, 5, 60), "AutoGasTapSpeedIncrement": (5, 0, 30), "AutoGasResumeGuard": (1, 0, 1),
  "AutoResumeFromGas": (1, 0, 2), "AutoResumeFromGasSpeedMode": (0, 0, 3), "AutoResumeFromBrakeRelease": (0, 0, 1),
  "AutoResumeFromBrakeCarSpeed": (30, 5, 60), "AutoResumeFromBrakeReleaseDist": (10, 2, 50),
  # s20/controls/cruise_resume.py cruise on near a lead, s20/controls/cruise_auto.py road limit speed
  "AutoCruiseOnLead": (0, 0, 1), "CruiseOnDist": (400, 0, 2500), "AutoSpeedUptoRoadSpeedLimit": (0, 0, 200),
  "AutoRoadSpeedLimitOffset": (-1, -1, 100), "AutoRoadSpeedAdjust": (50, -1, 100),
}
# the Remote HUD app's settings, names / defaults / ranges as g_blinker (selfdrive/apilot.json group S20HUD); they ride in
# every HUD packet (s20/hud/remote_hud.py), the map scales and the navi layout in navid's discovery broadcast
HUD_DEFAULTS = {
  "EonClusterHudFps": (10, 0, 15), "EonClusterHudMapFps": (3, 2, 5),
  "EonClusterHudBrightness": (0, 0, 100), "EonClusterHudDayBrightness": (65, 1, 100),
  "EonClusterHudNightBrightness": (35, 1, 100), "EonClusterHudJpegQuality": (55, 20, 95),
  "EonClusterHudOutputMode": (1, 1, 3), "EonClusterHudLayoutMode": (1, 1, 2), "EonClusterHudNaviLayout": (0, 0, 2),
  "EonClusterHudMapScaleTmap": (70, 30, 200), "EonClusterHudMapScaleKakao": (70, 30, 200),
  "EonClusterHudMapScaleNaver": (70, 30, 200),
  "EonClusterHudGuardrail": (1, 0, 1), "EonClusterHudHaze": (55, 0, 100), "EonClusterHudRoadZ": (100, -300, 300),
  "EonClusterHudPitchDyn": (60, 0, 200), "EonClusterHudViewPitch": (0, -50, 50), "EonClusterHudTmapIcon": (0, 0, 1),
  "EonClusterHudJunction": (2, 0, 2), "EonClusterHudScreenMode": (1, 1, 3), "EonClusterHudInfoBox": (1, 1, 2),
  "EonClusterHudTheme": (0, 0, 2), "EonClusterHudOrientation": (0, 0, 2), "EonClusterHudMirror": (0, 0, 1),
  "EonClusterHudPathFlip": (0, 0, 1), "EonClusterHudLanguage": (0, 0, 1), "EonClusterHudRadarInfo": (4, 0, 4),
  "EonClusterHudNavRoute": (1, 0, 1),
}
RANGES = {"S20NaviApp": (0, 4), "S20NaviSpeedCtrl": (0, 1), "AutoNaviSpeedCtrlEnd": (3, 20), "AutoNaviSpeedBumpTime": (1, 10),
          "AutoNaviSpeedBumpSpeed": (10, 60), "AutoNaviSpeedSafetyFactor": (80, 120), "AutoNaviSectionBoost": (0, 30),
          "AutoNaviSpeedDecelRate": (20, 300), "AutoNaviSpeedReleaseDist": (0, 100), "S20Hud": (0, 1),
          "McanHudTbt": (0, 1), "McanHudClock": (0, 1),
          "McanHudEta": (0, 1), "McanHudSignalTime": (0, 1), "McanHudLeadGo": (0, 1), "McanHudCameraText": (0, 1),
          "McanHudSignalStopGo": (0, 1)}
for _k, (_d, _lo, _hi) in (HUD_DEFAULTS | GLB_DEFAULTS).items():
  DEFAULTS[_k], RANGES[_k] = _d, (_lo, _hi)

_dir = None


def params_dir() -> str:
  global _dir
  if _dir is None:
    try:
      from openpilot.common.params import Params
      _dir = Params().get_param_path()
    except Exception:
      _dir = os.path.expanduser("~/.comma/params/d")
  return _dir


def get_int(key: str, d: str | None = None) -> int:
  default = DEFAULTS[key]
  try:
    with open(os.path.join(d or params_dir(), key)) as f:
      v = int(float(f.read().strip()))
  except (OSError, ValueError):
    return default
  lo, hi = RANGES.get(key, (v, v))
  return max(lo, min(hi, v))


def put_int(key: str, value: int, d: str | None = None) -> None:
  lo, hi = RANGES[key]
  path = os.path.join(d or params_dir(), key)
  with open(path + ".tmp", "w") as f:
    f.write(str(max(lo, min(hi, int(value)))))
  os.replace(path + ".tmp", path)


def values(d: str | None = None) -> dict:
  return {k: get_int(k, d) for k in DEFAULTS}


LANE_CHANGE_MODE_KEY = "S20LaneChangeMode"


def migrate_lane_change_mode(d: str | None = None) -> None:
  """once (2026-12-08): AutoLaneChangeEnabled became the lane change mode (0 nudge, 1 auto) and AutoLaneChangeTimer
  only the auto wait (1..5). Before, a timer > 0 alone meant auto and auto with timer 0 started at 1.0 s: the same
  behaviour is kept."""
  d = d or params_dir()
  marker = os.path.join(d, LANE_CHANGE_MODE_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # manager writes the key's default "0" before this runs
        return
  except OSError:
    pass
  try:
    timer = get_int("AutoLaneChangeTimer", d)
    if timer > 0 and not get_int("AutoLaneChangeEnabled", d):
      put_int("AutoLaneChangeEnabled", 1, d)
    if timer == 0:
      put_int("AutoLaneChangeTimer", 3, d)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


CAMERA_DEFAULTS_KEY = "S20NaviCamDefaults2"


def migrate_camera_defaults(d: str | None = None) -> None:
  """once (2026-12-12): a camera is slowed for earlier and softer, 0.40 m/s^2 instead of 0.80 and at its limit 5 s
  before it instead of 7 s (50 -> 30 camera: from 189 m instead of 134 m). Only the old defaults move; a value the
  driver chose stays."""
  d = d or params_dir()
  marker = os.path.join(d, CAMERA_DEFAULTS_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # manager writes the key's default "0" before this runs
        return
  except OSError:
    pass
  try:
    for key, old, new in (("AutoNaviSpeedCtrlEnd", 7, 5), ("AutoNaviSpeedDecelRate", 80, 40)):
      if get_int(key, d) == old:
        put_int(key, new, d)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


LONG_DEFAULTS_KEY = "S20LongDefaults1"
LONG_OLD_NEW = (
  # top accel with no lead at 60 / 80 / 110 / 140 km/h (f9816f8, 0.01 m/s^2); manager had already written the old ones
  ("CruiseMaxVals3", 130, 100), ("CruiseMaxVals4", 110, 85), ("CruiseMaxVals5", 95, 75), ("CruiseMaxVals6", 80, 60),
  # the vision curve speed's factor (%): slows more for curves
  ("AutoCurveSpeedFactor", 120, 155),
)


def migrate_long_defaults(d: str | None = None) -> None:
  """once (2026-12-12): the new top accel and curve factor defaults reach phones that stored the old ones. Only a
  value still at its old default moves; a value the driver chose stays."""
  d = d or params_dir()
  marker = os.path.join(d, LONG_DEFAULTS_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # manager writes the key's default "0" before this runs
        return
  except OSError:
    pass
  try:
    for key, old, new in LONG_OLD_NEW:
      path = os.path.join(d, key)
      try:
        with open(path) as f:
          v = int(float(f.read().strip()))
      except (OSError, ValueError):
        continue
      if v == old:
        with open(path + ".tmp", "w") as f:
          f.write(str(new))
        os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


def get_raw_int(key: str, default: int, lo: int, hi: int, d: str | None = None) -> int:
  """any plain param file (e.g. the HUD's EonClusterHud* settings), clamped; default when missing"""
  try:
    with open(os.path.join(d or params_dir(), key)) as f:
      v = int(float(f.read().strip()))
  except (OSError, ValueError):
    v = default
  return max(lo, min(hi, v))
