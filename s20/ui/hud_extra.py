"""
More driving / home screen data for the S20 screen app (s20uid -> ui.json), each cheap enough for s20uid's 20 Hz loop:
  - SelfdriveWatch: comma UI's selfdriveState timeout alerts (selfdrive/ui onroad alerts): nothing from selfdrived
    since going onroad -> "openpilot unavailable / waiting to start"; selfdriveState older than 5 s while engaged ->
    the full-screen red takeover for up to 10 s (soundd plays warningImmediate then, s20/ui/alert_sound.py), after
    that "system unresponsive / reboot". Never in the first 5 s onroad (as comma).
  - SteerTarget: the steering wheel angle controlsd aims for, from controlsState.desiredCurvature through opendbc's
    vehicle model, as latcontrol_angle does it (controlsd: curvature = -VM.calc_curvature(angle - offset), so
    angle = get_steer_from_curvature(-curvature) + angle offset), with paramsd's stiffness / roll / offset and the
    steer ratio controlsd really uses (the steer ratio settings, s20/ui/tune_view.py)
  - battery(): the phone battery from sysfs power_supply (capacity, status, current, charger)
  - traffic_light(): the nav app's traffic signal (s20navid guide file, "traffic_signal" stream)
  - CanChips: the brake lights (TCS13 BrakeLight) from openpilot's `can` stream (master's carState brakeLights is
    deprecated). Not with a CANParser like s20/hud/cluster_can.py: opendbc's parser is Python now and
    every CAN frame (~3000/s) through it would cost s20uid a good part of a core; instead the newest `can` packet
    (conflated socket, msgq skips the older ones without copying) is looked at once per screen frame and three
    addresses are decoded by hand (bit positions checked against hyundai_can_generated.dbc in the test).
"""
import math
import os
import time

# ---------- selfdriveState timeout (comma selfdrive/ui onroad alerts) ----------

SELFDRIVE_STATE_TIMEOUT = 5.0  # s, comma's UI and soundd
START_GRACE = 5.0              # s after going onroad before any of these (comma: 5 * UI_FREQ frames)
TAKEOVER_FOR = 10.0            # s of the full-screen takeover after the timeout (then the permanent one)
WAITING = ("오픈파일럿 사용 불가", "시작 대기 중", "normal", "mid", "selfdriveWaiting")
UNRESPONSIVE = ("즉시 운전하세요", "시스템 응답 없음", "critical", "full", "selfdriveUnresponsive")
UNRESPONSIVE_PERMANENT = ("시스템 응답 없음", "장치를 재부팅하세요", "normal", "mid", "selfdriveUnresponsivePermanent")


class SelfdriveWatch:
  def __init__(self):
    self.started_at: float | None = None

  def alert(self, started: bool, now: float, seen: bool, recv_time: float, enabled: bool):
    """(text1, text2, status, size, type) to show instead of selfdriveState's alert, or None.
    started: onroad (ignition), now / recv_time: monotonic s (recv_time: selfdriveState's last arrival),
    seen: it ever came, enabled: engaged in its last message"""
    if not started:
      self.started_at = None
      return None
    if self.started_at is None:
      self.started_at = now
    if now - self.started_at <= START_GRACE:
      return None
    if not seen or recv_time < self.started_at:  # onroad, but selfdrived never said anything since
      return WAITING
    missing = now - recv_time
    if missing <= SELFDRIVE_STATE_TIMEOUT:
      return None
    if enabled and missing - SELFDRIVE_STATE_TIMEOUT < TAKEOVER_FOR:
      return UNRESPONSIVE
    return UNRESPONSIVE_PERMANENT


# ---------- target steering angle ----------

class SteerTarget:
  def __init__(self):
    self.vm = None
    self.key = None
    self.base_sr = 0.0

  def set_car(self, cp) -> None:
    """the vehicle model for this car (a CarParams reader); rebuilt only when the car changes"""
    try:
      key = (str(cp.carFingerprint), float(cp.wheelbase), float(cp.centerToFront), float(cp.steerRatio),
             float(cp.tireStiffnessFrontPerMass), float(cp.tireStiffnessRearPerMass))
      if key == self.key:
        return
      if cp.wheelbase < 0.5 or cp.steerRatio <= 0 or cp.tireStiffnessFrontPerMass <= 0 or cp.tireStiffnessRearPerMass <= 0:
        return  # an empty / unknown car: no model (it would divide by zero)
      from opendbc.car.vehicle_model import VehicleModel
      self.vm, self.key, self.base_sr = VehicleModel(cp), key, float(cp.steerRatio)
    except Exception:
      self.vm = None

  def angle(self, curvature: float, v_ego: float, stiffness: float, steer_ratio: float, roll: float,
            offset_deg: float) -> float | None:
    """steering wheel angle in degrees (+ left) for the desired curvature, None without a car.
    steer_ratio <= 0 (paramsd not up yet): the car's own"""
    if self.vm is None:
      return None
    try:
      self.vm.update_params(max(stiffness, 0.1), max(steer_ratio if steer_ratio > 0 else self.base_sr, 0.1))
      a = math.degrees(self.vm.get_steer_from_curvature(-curvature, max(v_ego, 0.0), roll)) + offset_deg
    except (ArithmeticError, ValueError):
      return None
    return a if math.isfinite(a) else None


# ---------- phone battery ----------

POWER_SUPPLY = os.getenv("S20_POWER_SUPPLY", "/sys/class/power_supply")
_STATES = {"Charging": "charging", "Discharging": "discharging", "Full": "full", "Not charging": "not_charging"}
_PLUGS = (("ac", "ac"), ("usb", "usb"), ("wireless", "wireless"), ("dc", "ac"))


def _read(path: str) -> str:
  try:
    with open(path) as f:
      return f.read().strip()
  except (OSError, UnicodeDecodeError):
    return ""


def _int(s: str) -> int | None:
  try:
    return int(float(s))
  except ValueError:
    return None


def current_ma(raw: int, status: str, samsung: bool) -> int:
  """battery current in mA, + = into the battery (Android's BatteryManager sign).
  Units: the Linux power_supply ABI says uA; Samsung's battery driver (sec_battery) asks its fuel gauge for mA
  (SEC_BATTERY_CURRENT_MA). A Samsung value too big for mA is still taken as uA.
  Sign: Samsung and Android count charging as +, some Qualcomm gauges the other way round: the status decides."""
  ma = float(raw) if samsung and abs(raw) <= 20000 else raw / 1000.0
  if (status == "Charging" and ma < -5) or (status == "Discharging" and ma > 5):
    ma = -ma
  return int(round(ma))


def voltage_mv(raw: int | None) -> int | None:
  """battery (or, batteryless, the power module's) voltage in mV: the power_supply ABI says uV, some Samsung kernels
  give mV; anything that is neither (0, a bad read) is unknown"""
  if raw is None:
    return None
  if 100000 <= raw <= 10000000:
    return int(round(raw / 1000.0))
  if 1000 <= raw <= 10000:
    return raw
  return None


def battery(root: str = POWER_SUPPLY) -> dict | None:
  """{"pct", "state" (charging / discharging / full / not_charging / unknown), "ma" (+ charging, None unknown),
  "mv" (voltage, None unknown), "plug" (ac / usb / wireless / "" none or unknown), "plugged", "fast"} or None without
  a battery. Batteryless (a power module on the battery connector) the gauge still reports: pct is a guess from the
  voltage, mv and ma are the module's voltage and the phone's draw (shown on the home screen)"""
  b = os.path.join(root, "battery")
  pct = _int(_read(os.path.join(b, "capacity")))
  if pct is None or _read(os.path.join(b, "present")) == "0":
    return None
  status = _read(os.path.join(b, "status"))
  state = _STATES.get(status, "unknown")
  samsung = os.path.exists(os.path.join(b, "batt_full_capacity"))  # sec_battery (autostart.sh writes the charge limit there)
  raw = _int(_read(os.path.join(b, "current_now")))
  if raw is None:
    raw = _int(_read(os.path.join(b, "current_avg")))
  plug = ""
  for name, kind in _PLUGS:
    if _read(os.path.join(root, name, "online")) == "1":
      plug = kind
      break
  # sec_battery's battery/online is the cable type (POWER_SUPPLY_TYPE_*: 1 battery = no cable, 3 mains, 4.. usb)
  online = _int(_read(os.path.join(b, "online")))
  plugged = bool(plug) or state in ("charging", "full") or (samsung and online is not None and online > 1)
  if not plug and samsung and online is not None and online > 1:
    plug = "ac" if online == 3 else "usb" if 4 <= online <= 8 else ""
  fast = "fast" in _read(os.path.join(b, "charge_type")).lower()
  mv = voltage_mv(_int(_read(os.path.join(b, "voltage_now"))))
  if mv is None:
    mv = voltage_mv(_int(_read(os.path.join(b, "voltage_avg"))))
  return {"pct": max(0, min(100, pct)), "state": state, "ma": None if raw is None else current_ma(raw, status, samsung),
          "mv": mv, "plug": plug, "plugged": plugged, "fast": fast}


# ---------- traffic light (nav app, s20navid guide file) ----------

SIGNAL_STALE_S = 3.0  # C-ITS phases change every few seconds: hide older readings (navi_route uses 2 s for control)


def traffic_light(root: dict, now: float | None = None) -> dict | None:
  """{"dist": m, "lamps": [[kind, remaining s or -1], ...]} for the panel, kinds red / yellow / left / green;
  None when there is no fresh, readable signal (stale, flashing, no lit lamp)"""
  if not isinstance(root, dict):
    return None
  sig = root.get("traffic_signal")
  t = (root.get("stream_updated_at_ms") or {}).get("traffic_signal")
  if not isinstance(sig, dict) or t is None:
    return None
  now = time.time() if now is None else now
  try:
    age = now - float(t) / 1000.0
  except (TypeError, ValueError):
    return None
  if not -5.0 <= age <= SIGNAL_STALE_S or sig.get("blink"):
    return None
  from s20.hud.navi_route import NavigationRouteData as N, _first, _number
  dist = _number(_first(sig, ("distance_m", "distance")), -1.0)
  entries = sig.get("signals")
  if dist <= 0 or not isinstance(entries, list):
    return None
  lamps: dict = {}
  for e in entries:
    if not isinstance(e, dict):
      continue
    move, phase = N._signal_movement(e.get("guide")), N._signal_phase(e.get("state"))
    if phase is None or move == "right":
      continue
    if move == "left":  # the left arrow: green = lit, its red = the arrow off; yellow is the shared yellow lamp
      kind = {"green": "left", "yellow": "yellow"}.get(phase)
    else:  # straight, or a signal with one unnamed head
      kind = phase
    if kind is None or kind in lamps:
      continue
    rem = _number(_first(e, ("remaining_sec", "remain_sec")), -1.0)
    lamps[kind] = int(max(0.0, rem - max(age, 0.0))) if rem >= 0 else -1
  if not lamps:
    return None
  order = ("red", "yellow", "left", "green")
  return {"dist": int(round(dist)), "lamps": [[k, lamps[k]] for k in order if k in lamps]}


# ---------- brake lights from CAN ----------

TCS13 = 916        # hyundai_can_generated.dbc, panda bus 0 (C-CAN)
CAN_HOLD_S = 1.0   # a value counts this long after its frame (TCS13 50 Hz)


class CanChips:
  def __init__(self):
    self.sock = None
    self.brake_light = (False, -1e9)

  def update(self, frames, now: float) -> None:
    """frames: (address, data, src) of one `can` packet; bus 0 only (src 128+ are our own sends)"""
    for addr, dat, src in frames:
      if src != 0:
        continue
      if addr == TCS13 and len(dat) >= 2:
        self.brake_light = (bool(dat[1] & 0x08), now)     # BrakeLight 11|1@1+

  def poll(self, messaging, now: float) -> None:
    """look at the newest `can` packet (conflated socket: nothing queues up between screen frames)"""
    try:
      if self.sock is None:
        self.sock = messaging.sub_sock("can", conflate=True, timeout=0)
      m = messaging.recv_one_or_none(self.sock)
      if m is not None:
        self.update(((c.address, c.dat, c.src) for c in m.can), now)
    except Exception:
      pass

  def brake_lights(self, now: float) -> bool | None:
    return self.brake_light[0] if now - self.brake_light[1] < CAN_HOLD_S else None


class Latest:
  """the newest message of a fast service, read only when the screen data is built (not in s20uid's SubMaster: a
  100 Hz service there wakes the loop 100 more times a second for nothing)"""
  def __init__(self, service: str):
    self.service, self.sock, self.msg, self.t = service, None, None, -1e9

  def get(self, messaging, now: float, max_age: float):
    try:
      if self.sock is None:
        self.sock = messaging.sub_sock(self.service, conflate=True, timeout=0)
      m = messaging.recv_one_or_none(self.sock)
      if m is not None:
        self.msg, self.t = getattr(m, self.service), now
    except Exception:
      pass
    return self.msg if now - self.t < max_age else None


PLAN_HOLD_S = 0.5


def plan_label(long_active: bool, source: str) -> str:
  """the longitudinal source chip: OFF (openpilot is not doing the speed now: not engaged, paused by the brake, the gas
  held, the stock SCC), LEAD (the lead's plan), E2E (the driving model: curves, lights), ACC (the set speed)"""
  if not long_active:
    return "OFF"
  return "LEAD" if source.startswith("lead") else "E2E" if source == "e2e" else "ACC"


class PlanSource:
  """the chip, held PLAN_HOLD_S before it changes (while cruising the planner's choice flips between near-equal
  candidates); OFF, and the first label after OFF, at once"""
  def __init__(self):
    self.shown, self.pending, self.since = "OFF", None, 0.0

  def update(self, long_active: bool, source: str, now: float) -> str:
    want = plan_label(long_active, source)
    if want == self.shown or want == "OFF" or self.shown == "OFF":
      self.shown, self.pending = want, None
    elif want != self.pending:
      self.pending, self.since = want, now
    elif now - self.since >= PLAN_HOLD_S:
      self.shown, self.pending = want, None
    return self.shown
