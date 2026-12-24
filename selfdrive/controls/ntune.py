import os
import fcntl
import signal
import json
import weakref
from enum import Enum

class LatType(Enum):
  NONE = 0
  TORQUE = 1

class GroupType:
  NONE = "none"
  TORQUE = "lat_torque_v4"
  COMMON = "common"
  SCC = "scc_v3"

CONF_PATH = '/data/ntune/'
CONF_LAT_TORQUE_FILE = '/data/ntune/'+GroupType.TORQUE+'.json'

ntunes = {}

# GC pilot: the accel / brake page's defaults, as the phone ROM's
# GC pilot (on request 2026-12-18): comfort brake 2.4 and stop distance 5.5 m as the reference (StopDistanceCarrot 550)
# GC pilot (2026-12-19): action time 0.2 s as the reference (LongActuatorDelay 20); 0.5 s crashed in the lead
# decel-to-stop maneuvers (2 and 3 m/s^2) of the longitudinal simulator
# GC pilot (on request 2026-12-24): stop distance 5.0 m, now that the stop behind a car goes by it (model_stop.py)
SCC_DEFAULTS = {"longActuatorDelay": 0.2, "comfortBrake": 2.4, "stopDistance": 5.0}
SCC_COMFORT_BRAKE_MIN = 2.3
# (version, key, old default, new default): a value still at the old default moves over once
SCC_OLD_DEFAULTS = ((2, "comfortBrake", 2.4, 2.6), (2, "stopDistance", 5.5, 5.0),
                    (3, "longActuatorDelay", 0.2, 0.5), (4, "comfortBrake", 2.6, 2.4), (4, "stopDistance", 5.0, 5.5),
                    (5, "longActuatorDelay", 0.5, 0.2), (6, "stopDistance", 5.5, 5.0))
SCC_DEFAULTS_VERSION = 6


def file_watch_handler(signum, frame):
  global ntunes
  for ntune in ntunes.values():
    ntune.handle()


class nTune():

  def get_ctrl(self):
    return self.ctrl() if self.ctrl is not None else None

  def __del__(self):
    if self.group is None:
      ntunes[self.key] = None
    print('__del__', self)

  def __init__(self, CP=None, ctrl=None, group=None):

    self.invalidated = False
    self.CP = CP
    self.ctrl = weakref.ref(ctrl) if ctrl is not None else None
    self.type = LatType.NONE
    self.group = GroupType.NONE if group is None else group
    self.config = {}
    self.key = str(self)

    if "LatControlTorque" in str(type(ctrl)):
      self.type = LatType.TORQUE
      self.file = CONF_LAT_TORQUE_FILE
    else:
      self.file = CONF_PATH + group + ".json"

    if not os.path.exists(CONF_PATH):
      os.makedirs(CONF_PATH)

    self.read()

    if self.group == GroupType.NONE:
      ntunes[self.key] = self

    try:
      signal.signal(signal.SIGIO, file_watch_handler)
      signal.siginterrupt(signal.SIGIO, False)
      fd = os.open(CONF_PATH, os.O_RDONLY)
      fcntl.fcntl(fd, fcntl.F_SETSIG, 0)
      fcntl.fcntl(fd, fcntl.F_NOTIFY, fcntl.DN_MODIFY | fcntl.DN_CREATE | fcntl.DN_MULTISHOT)
    except Exception as ex:
      print("exception", ex)
      pass

  def handle(self):
    try:
      if os.path.getsize(self.file) > 0:
        with open(self.file, 'r') as f:
          self.config = json.load(f)

        if self.checkValid():
          self.write_config(self.config)

        self.invalidated = True

    except:
      pass

  def check(self):
    if self.invalidated:
      self.invalidated = False
      self.update()

  def read(self):
    success = False
    try:
      if os.path.getsize(self.file) > 0:
        with open(self.file, 'r') as f:
          self.config = json.load(f)

        if self.checkValid():
          self.write_config(self.config)

        self.update()
        success = True
    except:
      pass

    if not success:
      try:
        self.write_default()
        with open(self.file, 'r') as f:
          self.config = json.load(f)
          if self.checkValid():
            self.write_config(self.config)
          self.update()
      except:
        pass

  def checkValue(self, key, min_, max_, default_):
    updated = False

    if key not in self.config:
      self.config.update({key: default_})
      updated = True
    elif min_ > self.config[key]:
      self.config.update({key: min_})
      updated = True
    elif max_ < self.config[key]:
      self.config.update({key: max_})
      updated = True

    return updated

  def checkValid(self):

    if self.type == LatType.TORQUE or self.group == GroupType.TORQUE:
      return self.checkValidTorque()
    elif self.group == GroupType.COMMON:
      return self.checkValidCommon()
    elif self.group == GroupType.SCC:
      return self.checkValidSCC()

    return False

  def update(self):

    if self.type == LatType.TORQUE:
      self.updateTorque()

  def checkValidCommon(self):
    updated = False

    if self.checkValue("pathFactor", 0.9, 1.1, 0.96):
      updated = True

    # nPilotOS: S20 main camera, cm left of the car's centre line (right: negative); modeld moves it onto the line, 0: no shift
    if self.checkValue("cameraOffset", -20.0, 20.0, 0.0):
      updated = True

    return updated

  def checkValidTorque(self):
    updated = False

    if self.checkValue("latAccelFactor", 0.5, 4.5, 2.3):
      updated = True
    if self.checkValue("friction", 0.0, 0.2, 0.1):
      updated = True
    if self.checkValue("angle_deadzone", 0.0, 2.0, 0.0):
      updated = True
    if self.checkValue("useLiveTorque", 0.0, 1.0, 1.0):
      updated = True

    return updated

  def checkValidSCC(self):
    updated = False

    # GC pilot: the planner (selfdrive/carrot/carrot_functions.py, longitudinal_planner.py) reads these live.
    # Defaults: the reference's action time 0.2 s, brake strength 2.4; stop distance 5.0 m. A value still at an
    # earlier GC default moves over once (v2: 2.4 -> 2.6 and 5.5 -> 5.0 m; v3: 0.2 -> 0.5 s; v4: back to 2.4 and
    # 5.5 m; v5: 0.5 -> 0.2 s; v6: 5.5 -> 5.0 m).
    version = self.config.get("plannerDefaults", 0)
    if version < SCC_DEFAULTS_VERSION:
      for ver, key, old, new in SCC_OLD_DEFAULTS:
        if version < ver and key in self.config and abs(float(self.config[key]) - old) < 1e-3:
          self.config[key] = new
      self.config["plannerDefaults"] = SCC_DEFAULTS_VERSION
      updated = True

    if self.checkValue("longActuatorDelay", 0.1, 1.0, SCC_DEFAULTS["longActuatorDelay"]):
      updated = True

    if self.checkValue("comfortBrake", SCC_COMFORT_BRAKE_MIN, 3.0, SCC_DEFAULTS["comfortBrake"]):
      updated = True

    if self.checkValue("stopDistance", 4., 7., SCC_DEFAULTS["stopDistance"]):
      updated = True

    return updated

  def updateTorque(self):
    torque = self.get_ctrl()
    if torque is not None:
      torque.steering_angle_deadzone_deg = float(self.config["angle_deadzone"])
      # torqued 학습값을 쓰는 동안(useLiveTorque 켜짐 + 유효한 학습값)은 controlsd가 넣은 값을 둔다
      if not torque.use_live_torque:
        torque.torque_params.latAccelFactor = float(self.config["latAccelFactor"])
        torque.torque_params.friction = float(self.config["friction"])
        torque.torque_params.latAccelOffset = 0.0
        # PID 출력 한계도 nTune latAccelFactor 기준으로 다시 계산(안 하면 차량 기본값 기준 한계가 남아 출력이 1.0을 넘음)
        torque.update_limits()

  def read_cp(self):

    try:
      if self.CP is not None:

        if self.type == LatType.TORQUE:
          self.config["latAccelFactor"] = self.CP.lateralTuning.torque.latAccelFactor
          self.config["friction"] = round(self.CP.lateralTuning.torque.friction, 3)
          self.config["angle_deadzone"] = round(self.CP.lateralTuning.torque.steeringAngleDeadzoneDeg, 1)

    except:
      pass

  def write_default(self):

    try:
      self.read_cp()
      self.checkValid()
      self.write_config(self.config)
    except:
      pass

  def write_config(self, conf):
    try:
      with open(self.file, 'w') as f:
        json.dump(conf, f, indent=2, sort_keys=False)
        os.chmod(self.file, 0o666)
    except IOError:

      try:
        if not os.path.exists(CONF_PATH):
          os.makedirs(CONF_PATH)

        with open(self.file, 'w') as f:
          json.dump(conf, f, indent=2, sort_keys=False)
          os.chmod(self.file, 0o666)
      except:
        pass


def ntune_get(group, key):
  global ntunes
  if group not in ntunes:
    ntunes[group] = nTune(group=group)

  ntune = ntunes[group]

  if ntune.config == None or key not in ntune.config:
    ntune.read()

  v = ntune.config[key]

  if v is None:
    ntune.read()
    v = ntune.config[key]

  return v


def ntune_common_get(key):
  return ntune_get(GroupType.COMMON, key)

def ntune_scc_get(key):
  return ntune_get(GroupType.SCC, key)

def ntune_scc_value(key, lo, hi):
  """the accel / brake page's value for the planner, clipped; its default when unreadable. Live: nTune re-reads
  the file when it changes (SIGIO)"""
  try:
    v = float(ntune_scc_get(key))
  except Exception:
    v = SCC_DEFAULTS[key]
  return min(hi, max(lo, v)) if v == v else SCC_DEFAULTS[key]

def ntune_long_delay():
  return ntune_scc_value("longActuatorDelay", 0.1, 1.0)

def ntune_comfort_brake():
  return ntune_scc_value("comfortBrake", SCC_COMFORT_BRAKE_MIN, 3.0)

def ntune_stop_distance():
  return ntune_scc_value("stopDistance", 4.0, 7.0)

def ntune_torque_get(key):
  return ntune_get(GroupType.TORQUE, key)

def ntune_init():
  group_values = [value for key, value in GroupType.__dict__.items() if not key.startswith('__') and not callable(value)]
  for group in group_values:
    nTune(group=group)

if __name__ == "__main__":
  ntune_init()