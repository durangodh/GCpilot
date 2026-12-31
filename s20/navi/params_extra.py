"""Settings openpilot's Params does not know (navigation speed control etc.), kept as plain files in the params
directory like any param, so APM (`echo > /data/params/d/<name>`) and the S20 settings app can set them. Each must also
be a PERSISTENT key in openpilot/common/params_keys.h, or manager's clear_all deletes it. Names follow g_blinker where the setting came from there."""
import os

DEFAULTS = {
  "S20NaviApp": 4,                   # nav app accepted: 0 none, 1 TMAP, 2 NAVER, 3 Kakao, 4 any (the one sending)
  "S20NaviAppLast": 1,               # the one used last (1..3): stays on the HUD with 4 while none is sending (remote_hud.py)
  "S20NaviSpeedCtrl": 1,             # slow down for speed cameras / bumps / section enforcement (openpilot long only)
  "AutoNaviSpeedCtrlEnd": 6,         # s before a camera to be at its limit (3..20), the reference's; 7 until 2026-12-12, 5 until 2026-12-19
  "AutoNaviSpeedBumpTime": 1,        # s before a speed bump to be at the bump speed (the reference's)
  "AutoNaviSpeedBumpSpeed": 35,      # km/h over a speed bump
  "AutoNaviSpeedSafetyFactor": 105,  # % of the camera / section limit aimed at
  "AutoNaviSectionBoost": 10,        # km/h allowed above the section limit while the average is low (0 off)
  "AutoNaviSpeedDecelRate": 120,     # deceleration toward a camera or bump, 0.01 m/s^2, the reference's; 80 until 2026-12-12, 40 until 2026-12-19
  "AutoNaviSpeedReleaseDist": 0,     # m before a camera where its limit stops (0: at the camera)
  "AutoNaviRearCameraHoldDistance": 100,  # m a rear camera's limit is kept after passing it (0: not kept), the reference's; 150 fixed until 2026-12-19
  "S20Hud": 0,                       # send openpilot's data to the S20 HUD phone's Remote HUD app (s20/hud)
  # stock HUD turn-by-turn over M-CAN (s20/hud/mcan_hud.py, g_blinker McanHud*); McanHudTbt needs a drive restart
  "McanHudTbt": 0, "McanHudClock": 1, "McanHudEta": 1, "McanHudSignalTime": 1, "McanHudLeadGo": 1,
  "McanHudCameraText": 1, "McanHudSignalStopGo": 1,
}
# the reference's lane change and auto turn control (selfdrive/controls/lib/desire_helper.py, s20/navi/atc.py) and
# g_blinker's remote / ESP32 blinker settings (s20/glb), names, defaults and ranges as theirs
GLB_DEFAULTS = {
  "LaneChangeNeedTorque": (0, -1, 1), "LaneChangeDelay": (0, 0, 100), "LaneChangeBsd": (0, -1, 1),
  "LaneChangeSpeedMin": (30, 10, 60), "AtcLaneChangeSpeedMin": (30, 10, 60),
  "AutoTurnControl": (0, 0, 1), "AutoTurnControlMode": (2, 0, 2), "AutoTurnControlSpeedTurn": (20, 0, 100), "AutoTurnControlTurnEnd": (6, 0, 30),
  "BtRemoteEnabled": (0, 0, 1), "CruiseButtonLongDelay": (40, 30, 150),
  "DhBcanBlinker": (0, 0, 1), "DhBcanBlinkerCancel": (0, 0, 1), "DhBcanBlinkerHold": (0, 0, 1),
  # route curve decel (s20/glb/noo_speed.py)
  "MapTurnSpeedFactor": (90, 50, 150), "AutoCurveSpeedLowerLimit": (30, 5, 80),
  "AutoCurveSpeedDecelRate": (0, 0, 300),
  # g_blinker's UI panel: the gear popup when the gear changes (screen app only)
  "ShowGearAnimation": (1, 0, 1),
  # g_blinker's Cruise panel (CruiseHelper; s20/controls/cruise_resume.py), names / defaults / ranges as g_blinker.
  # CruiseButtonLongDelay (above) and AutoNaviSpeedSafetyFactor (DEFAULTS) are in it too
  "AutoGasTokSpeed": (30, 5, 60), "AutoGasTapSpeedIncrement": (5, 0, 30), "AutoGasResumeGuard": (1, 0, 1),
  "AutoResumeFromGas": (1, 0, 2), "AutoResumeFromGasSpeedMode": (0, 0, 3), "AutoResumeFromBrakeRelease": (0, 0, 1),
  "AutoResumeFromBrakeCarSpeed": (30, 5, 60), "AutoResumeFromBrakeReleaseDist": (10, 2, 50),
  # s20/controls/cruise_resume.py cruise on near a lead, s20/controls/cruise_auto.py road limit speed
  "AutoCruiseOnLead": (0, 0, 1), "CruiseOnDist": (400, 0, 2500), "AutoSpeedUptoRoadSpeedLimit": (0, 0, 200),
  "AutoRoadSpeedLimitOffset": (-1, -1, 100), "AutoRoadSpeedAdjust": (0, -1, 100),
}
# the Remote HUD app's settings, names / defaults / ranges as g_blinker (selfdrive/apilot.json group S20HUD); they ride in
# every HUD packet (s20/hud/remote_hud.py), the map scales in navid's discovery broadcast
HUD_DEFAULTS = {
  "EonClusterHudFps": (10, 0, 15), "EonClusterHudMapFps": (3, 2, 5),
  "EonClusterHudBrightness": (0, 0, 100), "EonClusterHudDayBrightness": (65, 1, 100),
  "EonClusterHudNightBrightness": (35, 1, 100), "EonClusterHudJpegQuality": (55, 20, 95),
  "EonClusterHudMapScaleTmap": (70, 30, 200), "EonClusterHudMapScaleKakao": (70, 30, 200),
  "EonClusterHudMapScaleNaver": (70, 30, 200),
  "EonClusterHudGuardrail": (1, 0, 1), "EonClusterHudHaze": (55, 0, 100), "EonClusterHudRoadZ": (100, -300, 300),
  "EonClusterHudPitchDyn": (60, 0, 200), "EonClusterHudViewPitch": (0, -50, 50), "EonClusterHudTmapIcon": (0, 0, 1),
  "EonClusterHudJunction": (2, 0, 2), "EonClusterHudInfoBox": (1, 1, 2),
  "EonClusterHudTheme": (0, 0, 2), "EonClusterHudOrientation": (0, 0, 2), "EonClusterHudMirror": (0, 0, 1),
  "EonClusterHudPathFlip": (0, 0, 1), "EonClusterHudLanguage": (0, 0, 1), "EonClusterHudRadarInfo": (4, 0, 4),
  "EonClusterHudNavRoute": (1, 0, 1),
}
RANGES = {"S20NaviApp": (0, 4), "S20NaviAppLast": (1, 3), "S20NaviSpeedCtrl": (0, 1), "AutoNaviSpeedCtrlEnd": (3, 20), "AutoNaviSpeedBumpTime": (1, 10),
          "AutoNaviSpeedBumpSpeed": (10, 60), "AutoNaviSpeedSafetyFactor": (80, 120), "AutoNaviSectionBoost": (0, 30),
          "AutoNaviSpeedDecelRate": (20, 300), "AutoNaviSpeedReleaseDist": (0, 100), "AutoNaviRearCameraHoldDistance": (0, 300), "S20Hud": (0, 1),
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


CAMERA_DEFAULTS_KEY = "S20NaviCamDefaults2"


def migrate_camera_defaults(d: str | None = None) -> None:
  """once (2026-12-12): a camera is slowed for earlier and softer, 0.40 m/s^2 instead of 0.80 and at its limit 5 s
  before it instead of 7 s (50 -> 30 camera: from 189 m instead of 134 m). Only the old defaults move; a value the
  driver chose stays."""
  d = d or params_dir()
  marker = os.path.join(d, CAMERA_DEFAULTS_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done; a "0" from older builds runs it too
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


CAMERA_REF_KEY = "S20NaviCamRef1"


def migrate_camera_ref(d: str | None = None) -> None:
  """once (2026-12-19), after migrate_camera_defaults: cameras and bumps as the reference (562c031a6), at
  1.20 m/s^2 and at a camera's limit 6 s before it (100 -> 60 camera: from about 300 m instead of 670 m). Only the
  earlier defaults move (0.40 / 0.80, 5 s / 7 s); a value the driver chose stays."""
  _migrate_defaults(CAMERA_REF_KEY, (("AutoNaviSpeedCtrlEnd", 5, 6), ("AutoNaviSpeedCtrlEnd", 7, 6),
                                     ("AutoNaviSpeedDecelRate", 40, 120), ("AutoNaviSpeedDecelRate", 80, 120)), d)


CURVE_REF_KEY = "S20CurveRef1"


def migrate_curve_ref(d: str | None = None) -> None:
  """once (2026-12-19), after migrate_curve_mode: the vision curve speed's factor as the reference now (its
  562c031a6, AutoCurveSpeedFactor 100 %), from the earlier default 120 % (about 9 % faster through a curve). A value
  the driver chose stays."""
  _migrate_defaults(CURVE_REF_KEY, (("AutoCurveSpeedFactor", 120, 100),), d)


ROAD_ADJUST_REF_KEY = "S20RoadAdjustRef1"


def migrate_road_adjust_ref(d: str | None = None) -> None:
  """once (2026-12-20): when the road limit goes down, the set speed is kept, as the reference (562c031a6,
  AutoRoadSpeedAdjust 0), from the earlier default 50 (halfway). A value the driver chose stays."""
  _migrate_defaults(ROAD_ADJUST_REF_KEY, (("AutoRoadSpeedAdjust", 50, 0),), d)


CURVE_MODE_KEY = "S20CurveMode1"
# the old curve choice (CurveSpeedSource 0 model, 1 map, 2 both) to CurveSpeedMode (0 off, 1 model, 2 model + map, 3 map)
CURVE_OLD_TO_MODE = {0: 1, 1: 3, 2: 2}


def migrate_curve_mode(d: str | None = None) -> None:
  """once (2026-12-13): the curve slowdown choice moves from CurveSpeedSource (Options) to CurveSpeedMode (nTune,
  Curve) with four choices; the choice the driver made keeps its meaning (map -> 3, the model while there is no
  route as before, both -> 2, model -> 1). The
  vision curve speed's factor goes back to the reference's 120 % where it is still at the earlier default 155."""
  d = d or params_dir()
  marker = os.path.join(d, CURVE_MODE_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done; a "0" from older builds runs it too
        return
  except OSError:
    pass
  try:
    try:
      with open(os.path.join(d, "CurveSpeedSource")) as f:
        old = int(float(f.read().strip()))
    except (OSError, ValueError):
      old = 0
    path = os.path.join(d, "CurveSpeedMode")
    with open(path + ".tmp", "w") as f:
      f.write(str(CURVE_OLD_TO_MODE.get(old, 1)))
    os.replace(path + ".tmp", path)
    path = os.path.join(d, "AutoCurveSpeedFactor")
    try:
      with open(path) as f:
        factor = int(float(f.read().strip()))
    except (OSError, ValueError):
      factor = None
    if factor == 155:
      with open(path + ".tmp", "w") as f:
        f.write("120")
      os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


CURVE_ROM_KEY = "S20CurveRom1"
# CurveSpeedMode before (0 basic, 1 model, 2 model + map near a maneuver, 3 map) to now (0 basic, 1 map near a
# maneuver, 2 map): the model's own curve speed is no longer a choice
CURVE_MODE_TO_ROM = {0: 0, 1: 0, 2: 1, 3: 2}


def migrate_curve_rom(d: str | None = None) -> None:
  """once (2026-12-21), after migrate_curve_mode: the curve slowdown choice as the phone ROM, three choices (0 basic,
  1 map near a maneuver, 2 map); model -> basic, model + map -> map near a maneuver, map -> map"""
  d = d or params_dir()
  marker = os.path.join(d, CURVE_ROM_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done
        return
  except OSError:
    pass
  try:
    path = os.path.join(d, "CurveSpeedMode")
    try:
      with open(path) as f:
        old = int(float(f.read().strip()))
    except (OSError, ValueError):
      old = 1  # the earlier default, model
    with open(path + ".tmp", "w") as f:
      f.write(str(CURVE_MODE_TO_ROM.get(old, 0)))
    os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass

ATC_ON_OFF_KEY = "S20AtcOnOff1"
# the reference's AutoTurnControl (0 off, 1 steering, 2 steering and speed, 3 speed only) to on / off and its mode
ATC_OLD_TO_ON_MODE = {0: (0, 2), 1: (1, 0), 2: (1, 2), 3: (1, 1)}
ATC_MODE_TO_REF = {0: 1, 1: 3, 2: 2}


def atc_mode(on, mode) -> int:
  """the reference's AutoTurnControl from ATC on / off and its mode (0 steering, 1 speed, 2 steering and speed)"""
  return ATC_MODE_TO_REF.get(mode, 2) if on else 0


def migrate_atc_on_off(d: str | None = None) -> None:
  """once (2026-12-19, on request): ATC is a switch (AutoTurnControl 0 / 1) with its mode (AutoTurnControlMode 0
  steering, 1 speed, 2 steering and speed); the reference's 1 / 2 / 3 keep their meaning, 0 stays off"""
  d = d or params_dir()
  marker = os.path.join(d, ATC_ON_OFF_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done; a "0" from older builds runs it too
        return
  except OSError:
    pass
  try:
    try:
      with open(os.path.join(d, "AutoTurnControl")) as f:
        old = int(float(f.read().strip()))
    except (OSError, ValueError):
      old = 0
    on, mode = ATC_OLD_TO_ON_MODE.get(old, (0, 2))
    for key, value in (("AutoTurnControl", on), ("AutoTurnControlMode", mode)):
      path = os.path.join(d, key)
      with open(path + ".tmp", "w") as f:
        f.write(str(value))
      os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


AUTOSPEED_ON_KEY = "S20AutospeedOn1"


def migrate_autospeed_on(d: str | None = None) -> None:
  """once (2026-12-14): Autospeed (the ExperimentalMode param) is on by default as the phone ROM's; manager had
  written the earlier default "0" on every device, so turn it on once. Turned off later, it stays off."""
  d = d or params_dir()
  marker = os.path.join(d, AUTOSPEED_ON_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done; a "0" from older builds runs it too
        return
  except OSError:
    pass
  try:
    path = os.path.join(d, "ExperimentalMode")
    with open(path + ".tmp", "w") as f:
      f.write("1")
    os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


LONG_REF_DEFAULTS_KEY = "S20LongRefDefaults2"
# (key, the earlier phone ROM default, the reference's)
LONG_REF_DEFAULTS = (("TFollowGap1", 100, 110), ("TFollowGap3", 150, 140), ("TFollowGap4", 180, 160),
                     ("CruiseEcoControl", 0, 2))


def migrate_long_ref_defaults(d: str | None = None) -> None:
  """once (2026-12-19): the following times by the distance button (1.1 / 1.2 / 1.4 / 1.6 s) and the eco cruise
  (CruiseEcoControl 2) as the reference's. Only the earlier defaults move; a value the driver chose stays."""
  _migrate_defaults(LONG_REF_DEFAULTS_KEY, LONG_REF_DEFAULTS, d)


T_FOLLOW_ROM_KEY = "S20TFollowRom1"
# (key, the reference's default, the phone ROM's)
T_FOLLOW_ROM = (("TFollowGap1", 110, 100), ("TFollowGap3", 140, 150), ("TFollowGap4", 160, 180))


def migrate_t_follow_rom(d: str | None = None) -> None:
  """once (2026-12-20), after migrate_long_ref_defaults: the following times by the gap now set the phone ROM's
  planner, with its 1.0 / 1.2 / 1.5 / 1.8 s; only the reference's defaults move, a value the driver chose stays"""
  _migrate_defaults(T_FOLLOW_ROM_KEY, T_FOLLOW_ROM, d)


CRUISE_MAX_REF_KEY = "S20CruiseMaxRef1"
CRUISE_MAX_REF = (160, 200, 160, 130, 110, 95, 80)  # the reference's CruiseMaxVals0..6, 0.01 m/s^2


def migrate_cruise_max_ref(d: str | None = None) -> None:
  """once (2026-12-18): the top accel by speed (CruiseMaxVals0..6, back in nTune) set to the reference's values. An
  earlier GC pilot had these keys with other values, whose files may still be there."""
  d = d or params_dir()
  marker = os.path.join(d, CRUISE_MAX_REF_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":
        return
  except OSError:
    pass
  try:
    for i, v in enumerate(CRUISE_MAX_REF):
      path = os.path.join(d, f"CruiseMaxVals{i}")
      with open(path + ".tmp", "w") as f:
        f.write(str(v))
      os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


CRUISE_MAX_ROM_KEY = "S20CruiseMaxRom1"
CRUISE_MAX_ROM = (180, 140, 100, 50, 15, 10)  # the phone ROM's gas limits at 0, 10, 30, 70, 130, 150 km/h, 0.01 m/s^2


def migrate_cruise_max_rom(d: str | None = None) -> None:
  """once (2026-12-20), after migrate_cruise_max_ref: the top accel by speed now sets the accel limit (controlsd) at
  the phone ROM's speeds; the earlier values were for other speeds (and the reference planner), so all are set to the
  phone ROM's"""
  d = d or params_dir()
  marker = os.path.join(d, CRUISE_MAX_ROM_KEY)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":
        return
  except OSError:
    pass
  try:
    for i, v in enumerate(CRUISE_MAX_ROM):
      path = os.path.join(d, f"CruiseMaxVals{i}")
      with open(path + ".tmp", "w") as f:
        f.write(str(v))
      os.replace(path + ".tmp", path)
    with open(marker + ".tmp", "w") as f:
      f.write("1")
    os.replace(marker + ".tmp", marker)
  except OSError:
    pass


def _migrate_defaults(marker_key: str, items, d: str | None = None) -> None:
  d = d or params_dir()
  marker = os.path.join(d, marker_key)
  try:
    with open(marker) as f:
      if f.read().strip() == "1":  # missing until done; a "0" from older builds runs it too
        return
  except OSError:
    pass
  try:
    for key, old, new in items:
      path = os.path.join(d, key)
      try:
        with open(path) as f:
          value = int(float(f.read().strip()))
      except (OSError, ValueError):
        continue
      if value == old:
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
