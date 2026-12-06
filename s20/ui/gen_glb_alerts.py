#!/usr/bin/env python3
"""
Regenerate s20/ui/glb_alerts.json, g_blinker's alert wording, from g_blinker's selfdrive/controls/lib/events.py:
  git show g_blinker:selfdrive/controls/lib/events.py > /tmp/glb_events.py && python3 s20/ui/gen_glb_alerts.py /tmp/glb_events.py
The file is run with stand-ins for its old imports (cereal / common / selfdrive). Every EVENTS entry gives
{event name: {event type: [text 1, text 2, status, size, sound, dynamic]}}: g_blinker's alert as it showed it (status:
its colour normal / userPrompt / critical, size none / small / mid / full, its sound). Callbacks are run with stand-in
data; dynamic 1 = its text is made while driving (speeds, calibration %), s20/ui/glb_alerts.py takes master's text
for those. An event g_blinker has with no alert at all (it hid it) is {}.
"""
import json, os, sys, types


class _Any:
  """any attribute / call / index -> itself (enums like AlertStatus.normal, car.CarControl.HUDControl.VisualAlert)"""
  def __getattr__(self, name):
    return self

  def __call__(self, *a, **k):
    return self

  def __getitem__(self, k):
    return self


class _Names:
  """EventName.x -> "x" (the dict keys become names)"""
  def __getattr__(self, name):
    if name == "schema":
      return types.SimpleNamespace(enumerants={})
    return name


# the data the callbacks read (calibration %, the panda type, ...), and a Hyundai's car params
_SM = {"liveCalibration": types.SimpleNamespace(calPerc=0), "peripheralState": types.SimpleNamespace(pandaType="x"),
       "testJoystick": types.SimpleNamespace(axes=[]), "longitudinalPlan": types.SimpleNamespace(visionTurnSpeed=0.),
       "lateralPlan": types.SimpleNamespace(autoLaneChangeTimer=0)}
_CP = types.SimpleNamespace(minEnableSpeed=0., minSteerSpeed=0., carName="hyundai")
# callbacks whose text changes while driving (the others only wrap a fixed text: soft_disable_alert's func, ...)
_STATIC_CALLBACKS = {"func", "wrong_car_mode_alert"}


def load(path):
  any_ = _Any()
  hud = types.SimpleNamespace(VisualAlert=_Names(), AudibleAlert=_Names())
  car = types.SimpleNamespace(CarEvent=types.SimpleNamespace(EventName=_Names()), CarControl=types.SimpleNamespace(HUDControl=hud),
                              CarParams=any_)
  log = types.SimpleNamespace(ControlsState=types.SimpleNamespace(AlertSize=_Names(), AlertStatus=_Names()),
                              PandaState=types.SimpleNamespace(PandaType=_Names()))
  messaging = types.SimpleNamespace(SubMaster=any_)
  stubs = {
    "cereal": types.SimpleNamespace(log=log, car=car, messaging=messaging),
    "cereal.messaging": messaging,
    "common": types.ModuleType("common"), "common.conversions": types.SimpleNamespace(
      Conversions=types.SimpleNamespace(MS_TO_KPH=3.6, MS_TO_MPH=2.23694, MPH_TO_MS=0.44704, KPH_TO_MS=1 / 3.6)),
    "common.realtime": types.SimpleNamespace(DT_CTRL=0.01),
    "selfdrive": types.ModuleType("selfdrive"), "selfdrive.locationd": types.ModuleType("selfdrive.locationd"),
    "selfdrive.locationd.calibrationd": types.SimpleNamespace(MIN_SPEED_FILTER=15 * 0.44704),
  }
  saved = {k: sys.modules.get(k) for k in stubs}
  sys.modules.update(stubs)
  try:
    g = {"__name__": "glb_events"}
    with open(path, encoding="utf8") as f:
      exec(compile(f.read(), path, "exec"), g)
  finally:
    for k, v in saved.items():
      if v is None:
        sys.modules.pop(k, None)
      else:
        sys.modules[k] = v
  out = {}
  for name, by_type in g["EVENTS"].items():
    out.setdefault(str(name), {})
    for et, alert in by_type.items():
      dynamic = 0
      if not isinstance(alert, g["Alert"]):
        dynamic = int(getattr(alert, "__name__", "") not in _STATIC_CALLBACKS)
        alert = alert(_CP, _SM, True, 0)
      out[str(name)][str(et)] = [alert.alert_text_1, alert.alert_text_2, str(alert.alert_status),
                                 str(alert.alert_size), str(alert.audible_alert), dynamic]
  return out


if __name__ == "__main__":
  table = load(sys.argv[1])
  dst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "glb_alerts.json")
  with open(dst, "w", encoding="utf8") as f:
    json.dump(table, f, ensure_ascii=False, indent=1, sort_keys=True)
    f.write("\n")
  print(f"{dst}: {len(table)} events")
