"""Settings openpilot's Params does not know (navigation speed control etc.), kept as plain files in the params
directory like any param, so APM (`echo > /data/params/d/<name>`) and the S20 settings app can set them. Each must also
be a PERSISTENT key in openpilot/common/params_keys.h, or manager's clear_all deletes it (s20/tests/test_params_keys.py). Names follow g_blinker where the setting came from there."""
import os

DEFAULTS = {
  "S20NaviApp": 4,                   # nav app accepted: 0 none, 1 TMAP, 2 NAVER, 3 Kakao, 4 any (the one sending)
  "S20NaviSpeedCtrl": 1,             # slow down for speed cameras / bumps / section enforcement (openpilot long only)
  "AutoNaviSpeedCtrlEnd": 7,         # s before a camera to be at its limit (3..20)
  "AutoNaviSpeedBumpTime": 1,        # s before a speed bump to be at the bump speed (>= 2 used)
  "AutoNaviSpeedBumpSpeed": 35,      # km/h over a speed bump
  "AutoNaviSpeedSafetyFactor": 105,  # % of the camera / section limit aimed at
  "AutoNaviSectionBoost": 10,        # km/h allowed above the section limit while the average is low (0 off)
  "AutoNaviSpeedDecelRate": 80,      # deceleration toward a camera, 0.01 m/s^2
  "AutoNaviSpeedReleaseDist": 0,     # m before a camera where its limit stops (0: at the camera)
  "S20Hud": 0,                       # send openpilot's data to the S20 HUD phone's Remote HUD app (s20/hud)
  # stock HUD turn-by-turn over M-CAN (s20/hud/mcan_hud.py, g_blinker McanHud*); McanHudTbt needs a drive restart
  "McanHudTbt": 0, "McanHudClock": 1, "McanHudEta": 1, "McanHudSignalTime": 1, "McanHudLeadGo": 1,
  "McanHudCameraText": 1, "McanHudSignalStopGo": 1,
  "S20AlertVolume": 80,              # alert sound volume % in the screen app (comma's sounds; critical ones ramp to 100)
  "S20AlertWarning": 0,              # warning sounds (prompts, pre-alert): off by request, the screen alert stays
  "S20AlertCritical": 0,             # critical alert sounds (take control now, ...): off by request, the screen alert stays
  "ShowCarrotHud": 1,                # g_blinker: the carrot HUD box (bottom left of the driving screen), 0 hides it
  # carrot's lateral settings (s20/controls/carrot_lat.py); off / as learned by default
  "LateralTorqueCustom": 0, "LateralTorqueAccelFactor": 2780, "LateralTorqueFriction": 98,
  "LateralTorqueKpV": 80, "LateralTorqueKiV": 15, "LateralTorqueKf": 100,
  "SteerRatioRate": 100, "CustomSR": 0, "SteerActuatorDelay": 0, "NNFF": 0,
}
# g_blinker's lane change / NOO / remote / ESP32 blinker settings (s20/glb), names, defaults and ranges as g_blinker
GLB_DEFAULTS = {
  "LaneChangeEnabled": (1, 0, 1), "AutoLaneChangeEnabled": (0, 0, 1), "AutoLaneChangeTimer": (3, 0, 5),
  "AutoLaneChangeSpeed": (50, 0, 100), "LaneChangeNeedTorque": (0, -1, 1),
  "NavigationOnOpenpilot": (0, 0, 1), "NooMode": (0, 0, 3), "NooLaneChangeSpeed": (30, 10, 60), "NooTurnPocket": (1, 0, 1),
  "NooHighwayPrepare": (1000, 0, 2000), "NooLaneChangeDelay": (10, 0, 30), "RemoteLaneChangeDelay": (10, 0, 30),
  "BtRemoteEnabled": (0, 0, 1), "CruiseButtonLongDelay": (40, 30, 150),
  "PrevCruiseGap": (4, 1, 4),  # MAD GAP button 1..4 (s20/controls/cruise_gap.py)
  "DhBcanBlinker": (0, 0, 1), "DhBcanBlinkerCancel": (0, 0, 1), "DhBcanBlinkerHold": (0, 0, 1),
  # NOO turn decel / route curve decel / route steering (s20/glb/noo_speed.py, route_steer.py)
  "NooTurnSpeed": (30, 20, 60), "NooTurnEndTime": (6, 2, 12), "NooRouteSteer": (0, 0, 2),
  "TurnVisionControl": (0, 0, 1), "MapTurnSpeedFactor": (90, 50, 150), "AutoCurveSpeedLowerLimit": (30, 5, 80),
  "AutoCurveSpeedDecelRate": (0, 0, 300), "AutoCurveSpeedFactor": (120, 50, 300),
  "LatOffsetCm": (0, -15, 15),  # dragonpilot dp_lat_offset_cm: + left (s20/controls/lat_offset.py)
  # steering: % of the model's curvature steered, the torque controller's friction ramp (0.01 m/s^2 of lateral accel
  # error for the full friction; master 0.2); s20/controls/carrot_lat.py, controlsd
  "S20PathFactor": (96, 90, 110), "S20FrictionThreshold": (30, 10, 50),
  "S20LaneLines": (0, 0, 1),  # lane line mode: the lateral MPC along the lane centre (s20/controls/lane_planner.py)
  # g_blinker's UI panel: the nav app's map image on the right of the driving screen (near a NOO turn, or the whole
  # route with ShowRouteMapAlways; s20/ui/navi_map.py), the gear popup when the gear changes (screen app only)
  "ShowMapboxMap": (1, 0, 1), "ShowRouteMapAlways": (0, 0, 1), "ShowGearAnimation": (1, 0, 1),
  # longitudinal tuning / stock SCC set speed / recording / screen (s20/controls/long_tune.py, scc_speed.py)
  "S20StopDistance": (60, 40, 90),  # openpilot long: stop distance behind a stopped lead, 0.1 m (6.0 m)
  "S20ComfortBrake": (250, 200, 350),  # openpilot long: comfort braking, 0.01 m/s^2 (2.5)
  "S20RoadVideo": (0, 0, 1),        # record the road / wide camera video (hardware HEVC, ~300 MB/min)
  "S20SignalStopGo": (1, 0, 1),     # openpilot long: the model stops at red / goes at green lights, shown on screen (signal_stop.py)
  "S20DriveMode": (3, 1, 4),        # openpilot long: 1 ECO, 2 SAFE, 3 NORM, 4 FAST, MAD GAP held 1 s steps it (drive_mode.py)
  "S20DriveModeAuto": (1, 0, 1),    # SAFE in stopping / slow traffic, the chosen mode again when it flows (drive_mode.py)
  "S20LeadSlowdown": (1, 0, 1),     # openpilot long: a lead closing in lowers the cruise speed early (lead_speed.py)
  "S20McanLog": (0, 0, 1),          # record the M-CAN (panda bus 1) to /root/mcan_logs while onroad (s20/tools/mcan_logger.py)
  # pre-emptive overtake (s20/glb/auto_overtake.py): lead slower than the set speed by this many km/h (0 off),
  # start on the driver's nudge (0) or by itself (1), back to the right after passing, lowest speed (km/h)
  "S20OvertakeSpeed": (0, 0, 40), "S20OvertakeStart": (0, 0, 1), "S20OvertakeReturn": (1, 0, 1),
  "S20OvertakeMinSpeed": (60, 30, 100),
  # g_blinker's Cruise panel (CruiseHelper; s20/controls/mad.py, scc_speed.py), names / defaults / ranges as g_blinker.
  # CruiseButtonLongDelay (above) and AutoNaviSpeedSafetyFactor (DEFAULTS) are in it too
  "CruiseSpeedMin": (30, 5, 30), "SpeedFromPCM": (2, 1, 2), "AutoGasTokSpeed": (30, 5, 60),
  "AutoGasCancelSpeed": (30, 0, 60), "AutoGasTapSpeedIncrement": (5, 0, 30), "CruiseButtonMode": (0, 0, 3),
  "CruiseSpeedUnit": (10, 1, 20), "CruiseSpeedUnitBasic": (1, 1, 10),
  "CruiseSpeed1": (30, 0, 145), "CruiseSpeed2": (50, 30, 145), "CruiseSpeed3": (70, 30, 145),
  "CruiseSpeed4": (90, 30, 145), "CruiseSpeed5": (110, 30, 145),
  "AutoSpeedUptoRoadSpeedLimit": (0, 0, 120), "AutoRoadSpeedAdjust": (0, -100, 100),
  "AutoRoadSpeedLimitOffset": (0, -30, 30), "AutoGasResumeGuard": (1, 0, 1),
  "SccSmootherSyncGasPressed": (0, 0, 1),  # was S20GasSetSpeed (migrate() copies it once)
  "AutoResumeFromGas": (1, 0, 2), "AutoResumeFromGasSpeedMode": (0, 0, 3), "AutoResumeFromBrakeRelease": (0, 0, 1),
  "AutoResumeFromBrakeCarSpeed": (30, 5, 60), "AutoResumeFromBrakeReleaseDist": (10, 2, 50),
}
CRUISE_KEYS = ("CruiseSpeedMin", "SpeedFromPCM", "AutoGasTokSpeed", "AutoGasCancelSpeed", "AutoGasTapSpeedIncrement",
               "CruiseButtonMode", "CruiseSpeedUnit", "CruiseSpeedUnitBasic", "CruiseButtonLongDelay",
               "CruiseSpeed1", "CruiseSpeed2", "CruiseSpeed3", "CruiseSpeed4", "CruiseSpeed5",
               "AutoSpeedUptoRoadSpeedLimit", "AutoRoadSpeedAdjust", "AutoRoadSpeedLimitOffset", "AutoNaviSpeedSafetyFactor",
               "AutoGasResumeGuard", "SccSmootherSyncGasPressed", "AutoResumeFromGas", "AutoResumeFromGasSpeedMode",
               "AutoResumeFromBrakeRelease", "AutoResumeFromBrakeCarSpeed", "AutoResumeFromBrakeReleaseDist")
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
          "McanHudEta": (0, 1), "McanHudSignalTime": (0, 1), "McanHudLeadGo": (0, 1), "McanHudCameraText": (0, 1), "McanHudSignalStopGo": (0, 1), "S20AlertVolume": (20, 100), "S20AlertCritical": (0, 1), "S20AlertWarning": (0, 1), "ShowCarrotHud": (0, 1),
          "LateralTorqueCustom": (0, 1), "LateralTorqueAccelFactor": (500, 5000), "LateralTorqueFriction": (0, 300),
          "LateralTorqueKpV": (10, 300), "LateralTorqueKiV": (0, 100), "LateralTorqueKf": (50, 200),
          "SteerRatioRate": (30, 200), "CustomSR": (0, 300), "SteerActuatorDelay": (0, 100), "NNFF": (0, 1)}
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


def cruise_values(d: str | None = None) -> dict:
  """g_blinker's Cruise panel settings (s20/controls/mad.py)"""
  return {k: get_int(k, d) for k in CRUISE_KEYS}


RENAMED = {"S20GasSetSpeed": "SccSmootherSyncGasPressed"}  # old S20 name -> g_blinker's
# settings whose default changed, in order: each is set once to its new default (the phone already has the old default
# written by manager), S20SettingsVersion counts how many were applied. Append only.
# (key, new value or a function of the saved value), each applied once in order (VERSION_KEY counts them)
DEFAULT_CHANGES = (
  ("S20NaviSpeedCtrl", 1),
  ("LatOffsetCm", lambda v: -v),  # 2026-12-06: + is left now (it moved the car right): the car keeps where it was
)
VERSION_KEY = "S20SettingsVersion"


def migrate(d: str | None = None) -> None:
  """an S20 setting now under g_blinker's name keeps its value (once: the new file is written, the old one removed);
  a setting whose default (or meaning) changed gets the new default / its value converted once (DEFAULT_CHANGES)"""
  d = d or params_dir()
  for old, new in RENAMED.items():
    o, n = os.path.join(d, old), os.path.join(d, new)
    try:
      if os.path.exists(o):
        if not os.path.exists(n):
          with open(o) as f:
            v = int(float(f.read().strip()))
          put_int(new, v, d)
        os.remove(o)
    except (OSError, ValueError):
      pass
  _apply_default_changes(d)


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


def _apply_default_changes(d: str) -> None:
  path = os.path.join(d, VERSION_KEY)
  try:
    with open(path) as f:
      done = int(float(f.read().strip()))
  except (OSError, ValueError):
    done = 0
  if done >= len(DEFAULT_CHANGES):
    return
  try:
    for key, value in DEFAULT_CHANGES[max(done, 0):]:
      put_int(key, value(get_int(key, d)) if callable(value) else value, d)
    with open(path + ".tmp", "w") as f:
      f.write(str(len(DEFAULT_CHANGES)))
    os.replace(path + ".tmp", path)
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
