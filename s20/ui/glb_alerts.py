"""
g_blinker's alerts on the S20 screen:
  - present(): master's alert (selfdriveState.alertType "eventName/eventType" and its texts / status / size / sound) as
    g_blinker showed the same event (glb_alerts.json, made from g_blinker's events.py by gen_glb_alerts.py): its text,
    its colour (status), size and sound; nothing for what g_blinker hid (an event with no alert, or a warning /
    permanent alert of an event g_blinker has without it). Master's names for g_blinker's events (RENAME). Entry
    refusals and disengagements g_blinker did not have keep their reason, in g_blinker's form (openpilot Unavailable /
    the soft disable screen / TAKE CONTROL IMMEDIATELY), as do those of events g_blinker never had; their other alerts
    (master's newer ones, GC pilot's own) stay as master shows them. Size none: nothing drawn. Then everything still English in Korean (alert_ko.py), calibration as g_blinker
    "캘리중: N%"
  - words(): the texts of present()
  - navi_alert(): g_blinker cruise_helper's speed camera / bump alert (slowingDownSpeed / speedBump and their Notice
    forms): while the navigation limit is below the cluster speed, "과속카메라감지" / "과속방지턱감지", plus " 감속중"
    when openpilot is actually slowing for it (speed control on, openpilot longitudinal engaged). No sound, as g_blinker.
"""
import json, os, re

from s20.ui.alert_ko import ko

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "glb_alerts.json"), encoding="utf8") as _f:
  TABLE: dict = json.load(_f)

# master's name for the same event in g_blinker
RENAME = {
  "selfdriveInitializing": "controlsInitializing",
  "locationdTemporaryError": "sensorDataInvalid",
  "paramsdTemporaryError": "vehicleModelInvalid",
  "s20SignalStop": "trafficStopping",
  "s20SignalGo": "trafficSignGreen",
  "slowingDownCamera": "slowingDownSpeed",
  "driverDistracted1": "preDriverDistracted", "driverDistracted2": "promptDriverDistracted",
  "driverDistracted3": "driverDistracted",
  "driverUnresponsive1": "preDriverUnresponsive", "driverUnresponsive2": "promptDriverUnresponsive",
  "driverUnresponsive3": "driverUnresponsive",
}
# shown in g_blinker's form (colour, size, sound) but with master's own reason: g_blinker's name for them reads as another
# fault (locationd's error as "Sensor Data Invalid", paramsd's as the vehicle sensors)
OWN_TEXT = {"locationdTemporaryError", "paramsdTemporaryError"}
# master's event type -> g_blinker's: master split "override"; driver monitoring is permanent in master, a warning
# in g_blinker; GC pilot's quiet reverse (user disable) shows g_blinker's reverse screen "기어후진"
_ET = {"overrideLateral": "override", "overrideLongitudinal": "override"}
_ET_EVENT = {("reverseGear", "userDisable"): "permanent",
             # the signal stop / go alerts are permanent here (selfdrived adds them while engaged), warnings in g_blinker
             ("s20SignalStop", "permanent"): "warning", ("s20SignalGo", "permanent"): "warning"}
_DM = {"preDriverDistracted", "promptDriverDistracted", "driverDistracted", "preDriverUnresponsive",
       "promptDriverUnresponsive", "driverUnresponsive"}
# alert types that only inform: hidden when g_blinker did not show them
_INFO = {"warning", "permanent", "preEnable", "override"}

HIDDEN = ("", "", "normal", "none", "none")


def _glb_form(et: str, text1: str, text2: str, status: str, size: str, sound: str) -> tuple:
  """an entry refusal / disengagement g_blinker did not have, in g_blinker's form for that type"""
  reason = text2 or text1
  if et == "noEntry":
    return "openpilot Unavailable", reason, "normal", "mid", "refuse"
  if et == "softDisable":
    return "", reason, "userPrompt", "full", "none"
  if et == "immediateDisable":
    return "TAKE CONTROL IMMEDIATELY", reason, "critical", "full", "warningSoft"
  return text1, text2, status, size, sound


def _glb(alert_type: str, text1: str, text2: str, status: str, size: str, sound: str) -> tuple:
  name, _, et = (alert_type or "").partition("/")
  if not name:
    return text1, text2, status, size, sound
  g = RENAME.get(name, name)
  if g not in TABLE:  # an event g_blinker never had: as master, refusals and disengagements in g_blinker's form
    return _glb_form(et, text1, text2, status, size, sound)
  get = _ET_EVENT.get((name, et)) or _ET.get(et, et)
  if get not in TABLE[g] and g in _DM:
    get = "warning"
  a = TABLE[g].get(get)
  if a is None:
    return HIDDEN if et in _INFO else _glb_form(et, text1, text2, status, size, sound)
  t1, t2, st, sz, snd, dynamic = a
  if dynamic:
    if g == "calibrationIncomplete":  # g_blinker calibration_incomplete_alert
      m = re.search(r"(\d+)%", text1 or "")
      t1, t2 = (f"캘리중: {m.group(1)}%" if m else text1), text2
    elif get == "noEntry":
      t2 = text2 or text1
    else:
      t1, t2 = text1, text2
  if name in OWN_TEXT:
    reason = text2 or text1
    t1, t2 = (t1, reason) if t2 else (reason, t2)
  return t1, t2, st, sz, snd


def present(alert_type: str, text1: str, text2: str, status: str = "normal", size: str = "small",
            sound: str = "none") -> tuple[str, str, str, str, str]:
  """-> (text 1, text 2, status, size, sound) as g_blinker showed it, in Korean; size "none" and no texts: hidden"""
  t1, t2, st, sz, snd = _glb(alert_type, text1, text2, status, size, sound)
  if sz == "none":  # g_blinker draws nothing for these (engage / disengage sounds, steerSaturated)
    t1 = t2 = ""
  return ko(t1), ko(t2), st, sz, snd


def words(alert_type: str, text1: str, text2: str) -> tuple[str, str]:
  """the texts of present()"""
  return present(alert_type, text1, text2)[:2]


def navi_alert(cam: dict | None, v_kph: float, long_active: bool) -> str:
  if not cam or cam.get("source") not in ("cam", "bump", "section", "boost"):
    return ""
  cap = float(cam.get("cap_kph") or 0.0)
  if cap < 10.0 or v_kph <= cap:
    return ""
  kind = "과속방지턱감지" if cam.get("source") == "bump" else "과속카메라감지"
  return kind + (" 감속중" if cam.get("active") and long_active else "")
