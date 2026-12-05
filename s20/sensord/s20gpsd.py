#!/usr/bin/env python3
"""
GPS for the Galaxy S20 FE: the screen app (GpsBridge.java) writes every Android GNSS fix to /s20share/gps.json; this
publishes it as gpsLocationExternal (what ubloxd does on a comma device; the S20 navigation and screen read it) and
as gpsLocation (what openpilot reads on a device without a u-blox: common/gps.py, UbloxAvailable is never set here, so
selfdrived's GPS check uses it). A fix older than 2 s is sent with hasFix false (once a second), so consumers see the
GPS drop out instead of an old position.
"""
import json, math, os, time

from openpilot.cereal import log

SHARE = os.getenv("S20_SHARE", "/s20share")
GPS_FILE = os.path.join(SHARE, "gps.json")
FIX_MAX_AGE_NS = 2_000_000_000


def boottime_ns() -> int:
  return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


SERVICES = ("gpsLocationExternal", "gpsLocation")
UNKNOWN_VACC = 500.0  # m: an unknown vertical accuracy, as comma's qcomgpsd marks it (not 0, which reads as exact)


def to_msg(g: dict, now_ns: int, service: str = "gpsLocationExternal"):
  from openpilot.cereal import messaging
  dat = messaging.new_message(service, valid=True)
  fill(getattr(dat, service), g, now_ns)
  return dat


def fill(gps, g: dict, now_ns: int):
  """gpsLocationExternal fields from one gps.json record (Android Location fields)."""
  fresh = 0 <= now_ns - int(g["t"]) < FIX_MAX_AGE_NS
  gps.source = log.GpsLocationData.SensorSource.android
  gps.hasFix = fresh
  gps.flags = 1 if fresh else 0
  gps.latitude, gps.longitude, gps.altitude = float(g["lat"]), float(g["lon"]), float(g["alt"])
  gps.speed = float(g["speed"])
  gps.bearingDeg = float(g["bearing"])
  gps.horizontalAccuracy = float(g["acc"])
  vacc = float(g["vacc"])
  gps.verticalAccuracy = vacc if vacc > 0 else UNKNOWN_VACC  # GpsBridge writes 0 when Android has none
  gps.speedAccuracy = float(g["sacc"])
  gps.bearingAccuracyDeg = float(g["bacc"]) if g.get("has_bearing") else 180.0
  gps.unixTimestampMillis = int(g["unix_ms"])
  b = math.radians(gps.bearingDeg)
  gps.vNED = [gps.speed * math.cos(b), gps.speed * math.sin(b), 0.0] if g.get("has_bearing") else [0.0, 0.0, 0.0]
  gps.satelliteCount = max(-1, min(127, int(g.get("sats", -1))))
  return gps


def main():
  from openpilot.cereal import messaging
  pm = messaging.PubMaster(list(SERVICES))
  last_t, last_sent, g = None, 0.0, None
  while True:
    try:
      with open(GPS_FILE) as f:
        g = json.load(f)
    except (OSError, ValueError):
      pass  # no fix yet / being replaced
    now = time.monotonic()
    if g is not None and (g["t"] != last_t or now - last_sent >= 1.0):
      now_ns = boottime_ns()
      for service in SERVICES:
        pm.send(service, to_msg(g, now_ns, service))
      last_t, last_sent = g["t"], now
    time.sleep(0.05)


if __name__ == "__main__":
  main()
