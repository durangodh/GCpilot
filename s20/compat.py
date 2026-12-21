"""
The phone ROM's openpilot names some services as older openpilot did; GC pilot's code (written on newer openpilot)
asks for them by the newer names. SubMaster here takes either name and drops services the ROM does not have
(their seen / alive read as missing, which the HUD shows as unknown).
"""
from cereal import messaging
from cereal.services import SERVICE_LIST

ALIASES = {
  "extrinsicsCalibration": "liveCalibration",
  "lateralTorqueParameters": "liveTorqueParameters",
  "vehicleParameters": "liveParameters",
  "lateralDelay": "liveDelay",
}


def service_name(name: str) -> str:
  return name if name in SERVICE_LIST else ALIASES.get(name, name)


class _Names:
  def __init__(self, d):
    self.d = d

  def __getitem__(self, name):
    return self.d[service_name(name)]

  def get(self, name, default=None):
    return self.d.get(service_name(name), default)

  def __contains__(self, name):
    return service_name(name) in self.d


class SubMaster:
  def __init__(self, services, **kwargs):
    names = []
    for s in services:
      n = service_name(s)
      if n in SERVICE_LIST and n not in names:
        names.append(n)
    self.sm = messaging.SubMaster(names, **kwargs)
    self.seen, self.alive, self.valid = _Names(self.sm.seen), _Names(self.sm.alive), _Names(self.sm.valid)
    self.logMonoTime = _Names(self.sm.logMonoTime)

  def update(self, timeout=100):
    self.sm.update(timeout)

  def __getitem__(self, name):
    return self.sm[service_name(name)]
