#!/usr/bin/env python3
"""Crosswalks, stop lines, arrows and the diamonds before a crosswalk for the HUD app's 테슬라모드, read off the road by the
Jetson (s20/jetson/marks_server.py) in the road camera's picture. For drawing only: nothing that drives reads it.

As cars_link.py a program of its own that remote_hud.py runs. The Jetson lays the picture on a map of the road that goes
along with the car, so it is told ten times a second how the car moved and where the driving model has the lanes, and gets
the part of the picture with the road in it (full size, about 150 KB) at most five times a second: every 3 m, twice a second
while the car stands. The work there is done by one processor core, so nothing has to wait for the driving model; only the
sending is right after it has finished a picture, as its own pictures come over the same cable.

Tells it too which junctions the road map on the phone has ahead (junctions.py).

Reads modelV2, cameraOdometry, liveCalibration, carState and gpsLocationExternal. Writes MARKS_FILE: {"t": monotonic s, "speed", "turn": ours
then, "marks", "guides", "paint", "border", "posts" and "sides": as marks_server.py tells them}. cars_link.py reads the border
"""
import io
import json
import math
import os
import time
from collections import deque

from s20.hud.cars_link import LENGTH, MARKS_FILE, RETRY, RETRY_MAX, Link, jetson_address
from s20.hud import map_file
from s20.hud.junctions import Reader
from s20.util import write_json

PORT = 5596
APART, METRES, STANDING = 4, 3., 10  # a picture so many of the model's after the last one and so far on, or after so many
EVERY = 2               # of the model's pictures: one message
BEHIND = 0.03           # s that a picture may be newer than what is known of the car
LATE = 0.5              # s: a picture that nothing is known for by then is let go
LOWEST = 0.79           # of the picture's height: below is our own car
ANSWER_TIMEOUT = 3.0
SHOWN_S = 0.9           # an answer is drawn for so long


def road_part(data, width, height, stride, uv_offset, top, bottom):
  """NV12 -> (JPEG of the brightness from row top to bottom, JPEG of the color there: U above V, half as wide)"""
  from PIL import Image
  raw = memoryview(data)
  y = Image.frombuffer("L", (stride, height), raw[:stride * height], "raw", "L", 0, 1).crop((0, top, width, bottom))
  uv = Image.frombuffer("LA", (stride // 2, height // 2), raw[uv_offset:uv_offset + stride // 2 * 2 * (height // 2)], "raw", "LA", 0, 1)
  u, v = uv.crop((0, top // 2, width // 2, bottom // 2)).split()
  both = Image.new("L", (width // 2, bottom - top))
  both.paste(u, (0, 0))
  both.paste(v, (0, (bottom - top) // 2))
  out = []
  for one in (y, both):
    file = io.BytesIO()
    one.save(file, "JPEG", quality=80)
    out.append(file.getvalue())
  return out


def rows_of(view, focal, height):
  """the rows of the picture that hold the road: from a little over the horizon down to our own car"""
  horizon = height / 2 + focal * view[1][0] / max(view[2][0], .1)
  top = int(min(max(horizon - .05 * focal, 0), .6 * height)) // 16 * 16
  return top, int(LOWEST * height) // 16 * 16 + 16


def lanes(model):
  """what the driving model sees of the road; y to the left; None when it is not whole"""
  import numpy as np
  lines, edges = [*model.laneLines], [*model.roadEdges]
  if len(lines) != 4 or len(edges) != 2 or len(model.laneLineProbs) != 4 or len(model.roadEdgeStds) != 2:
    return None
  x = np.array(lines[0].x)
  if len(x) < 10 or any(len(line.y) != len(x) for line in lines + edges):
    return None

  def left(of):
    return [np.round(-np.array(line.y), 3).tolist() for line in of]
  told = {"x": np.round(x, 3).tolist(), "lines": left(lines), "edges": left(edges),
          "probs": [round(float(p), 3) for p in model.laneLineProbs], "stds": [round(float(s), 3) for s in model.roadEdgeStds]}
  return told if all(math.isfinite(v) for part in (told["x"], *told["lines"], *told["edges"], told["probs"], told["stds"]) for v in part) else None


def place(sm, now=None, wall=None):
  """(latitude, longitude, bearing, m/s, when) of the phone's GPS, or None: no fix, an old one or a poor one"""
  try:
    if not sm.seen["gpsLocationExternal"]:
      return None
    g = sm["gpsLocationExternal"]
    now, wall = time.monotonic() if now is None else now, time.time() if wall is None else wall
    since, measured = now - sm.logMonoTime["gpsLocationExternal"] * 1e-9, wall - g.unixTimestampMillis * 1e-3
    age = measured if since <= measured <= since + 2 else since  # as remote_hud.gps_fields: when it was measured, where the clocks agree
    out = float(g.latitude), float(g.longitude), float(g.bearingDeg), float(g.speed), now - age
    good = 0 <= age < 3 and 0 < g.horizontalAccuracy <= 20 and all(math.isfinite(v) for v in out)
    return out if good and 32 < out[0] < 39.5 and 124 < out[1] < 132 else None
  except (AttributeError, KeyError, TypeError, ValueError):
    return None


class Road:
  """what goes to the Jetson, and when"""
  def __init__(self, link, camera, write, clock=time.monotonic):
    self.link, self.camera, self.write, self.clock = link, camera, write, clock
    self.ego, self.waiting = deque(maxlen=40), None  # (t, speed, turn) not told yet; a picture until it is known how the car moved
    self.since, self.far, self.quiet, self.asked, self.answers, self.pictures = 99, 99., 0, None, 0, 0

  def turn(self, t, speed, turn, told, picture_of):
    """the driving model has finished the picture of time t. told(): what else is known; picture_of(camera's): its JSON and JPEGs"""
    self.listen()
    self.ego.append((t, speed, turn))
    self.since, self.quiet, self.far = self.since + 1, self.quiet + 1, self.far + abs(speed) * .05
    if self.waiting is None and self.since >= APART and (self.far >= METRES or self.since >= STANDING):
      seen = self.camera()
      if seen is not None:
        self.waiting, self.since, self.far = (seen[0], self.clock(), *picture_of(seen)), 0, 0.
    at, parts, extra = t, [], {}
    if self.waiting is not None:
      at, since, described, jpegs = self.waiting
      if t < at - BEHIND:
        if self.clock() - since > LATE:
          self.waiting = None
        return
      self.waiting, parts, extra = None, [LENGTH.pack(len(jpegs[0])), *jpegs], {"picture": described}
      self.pictures += 1
    elif self.quiet < EVERY:
      return
    self.quiet = 0
    ego = [one for one in self.ego if one[0] <= at]
    while self.ego and self.ego[0][0] <= at:
      self.ego.popleft()
    text = json.dumps({"t": at, "ego": ego, **told(), **extra}, separators=(",", ":")).encode()
    self.link.send(b"MOVE", b"".join([LENGTH.pack(len(text)), text, *parts]))
    self.asked = self.asked or self.clock()
    self.now = speed, turn

  def listen(self):
    while (heard := self.link.answer()) is not None:
      tag, payload = heard
      self.asked = None
      if tag == b"MARK":
        answer = json.loads(payload)
        self.answers += 1
        self.write(answer, *self.now)
      elif tag == b"ERR1":
        print(f"marks: {payload.decode('utf-8', 'replace')}", flush=True)
    if self.asked is not None and self.clock() - self.asked > ANSWER_TIMEOUT:
      raise ConnectionError("no answer")


# ---------- the program ----------

class Camera:
  def __init__(self):
    self.client = None

  def __call__(self):
    """(its time, the buffer) of the newest picture"""
    from msgq.visionipc import VisionIpcClient, VisionStreamType
    if self.client is None or not self.client.is_connected():
      self.client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_ROAD, True)
      if not self.client.connect(False):
        self.client = None
        return None
    buf = self.client.recv(60)
    return None if buf is None else (self.client.timestamp_eof * 1e-9, buf)


def run(address=jetson_address, connect=Link, seconds=None):
  from cereal import messaging
  from openpilot.common.transformations.camera import DEVICE_CAMERAS, _npilot_config
  from openpilot.system.hardware import NPILOT
  from s20.hud.cars_link import View
  focal = float((_npilot_config() if NPILOT else DEVICE_CAMERAS[("tici", "ar0231")]).fcam.focal_length)
  focal = float(os.environ.get("TEST_FOCAL", focal))
  sm = messaging.SubMaster(["modelV2", "cameraOdometry", "liveCalibration", "carState", "gpsLocationExternal"], poll="modelV2")
  map_ = Reader(map_file.PATH)
  camera, view, road = Camera(), View(), None
  wait, retry_at, said, begun, parent = RETRY, 0.0, None, time.monotonic(), os.getppid()

  def written(answer, speed, turn):
    shift = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()  # the camera's clock
    write_json(MARKS_FILE, {"t": answer["t"] - shift, "speed": speed, "turn": turn, "marks": answer["marks"],
                            "guides": answer.get("guides", []), "paint": answer.get("paint"), "border": answer.get("border"), "posts": answer.get("posts", []),
                            "sides": answer.get("sides")}, separators=(",", ":"))

  def picture_of(seen):
    t, buf = seen
    at = view.get(sm)
    top, bottom = rows_of(at, focal, buf.height)
    return ({"size": [buf.width, buf.height], "top": top, "focal": round(focal, 2), "view": [[round(float(v), 6) for v in row] for row in at],
             "full": True}, road_part(buf.data, buf.width, buf.height, buf.stride, buf.uv_offset, top, bottom))

  def told():
    m, c = sm["modelV2"], sm["carState"]
    out = {"signal": int(c.leftBlinker) - int(c.rightBlinker)}
    model = lanes(m)
    if model is not None:
      out["model"] = model
    if len(m.position.x) == len(m.position.y) > 9:
      out["way"] = [[round(v, 2) for v in m.position.x], [round(-v, 2) for v in m.position.y]]
    if str(m.meta.laneChangeState) in ("laneChangeStarting", "laneChangeFinishing"):
      out["changes"] = {"left": 1, "right": -1}.get(str(m.meta.laneChangeDirection), 0)
    roads = map_.told(place(sm))
    if roads is not None:
      out["roads"] = {**roads, "t": roads["t"] + time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()}
    out["cars"] = [[round(lead.x[0], 1), round(-lead.y[0], 1)] for lead in m.leadsV3 if lead.prob > .5 and len(lead.x) and len(lead.y)]
    return out

  while (seconds is None or time.monotonic() - begun < seconds) and os.getppid() == parent:
    sm.update(200)
    now = time.monotonic()
    if road is None:
      if now < retry_at:
        continue
      retry_at = now + wait
      try:
        host = address()
        if host is None:
          raise ConnectionError("no Jetson on the cable")
        road, since, wait = Road(connect(host, PORT), camera, written), now, RETRY
        print(f"marks: connected to the Jetson at {host}", flush=True)
      except Exception as e:
        wait = min(RETRY_MAX, 2 * wait)
        if str(e) != said:
          print(f"marks: {e}", flush=True)
          said = str(e)
      continue
    try:
      o, c = sm["cameraOdometry"], sm["carState"]
      if sm.updated["modelV2"] and sm.seen["cameraOdometry"] and sm.seen["carState"] and len(o.rot) == 3:
        turn = 0. if c.standstill or not math.isfinite(o.rot[2]) else -float(o.rot[2])
        back = -1 if str(c.gearShifter) == "reverse" else 1
        road.turn(o.timestampEof * 1e-9, 0. if c.standstill else back * abs(float(c.vEgo)), turn, told, picture_of)
      else:
        road.listen()
      if now - since > 60:
        print(f"marks: {road.answers} answers, {road.pictures} pictures in {now - since:.0f} s", flush=True)
        since, road.answers, road.pictures = now, 0, 0
    except Exception as e:
      print(f"marks: {e!r}", flush=True)
      road.link.close()
      road, retry_at, said = None, now + wait, str(e)
      wait = min(RETRY_MAX, 2 * wait)


def packet_marks(told, now=None):
  """MARKS_FILE for the packet, moved on by what the car has driven since: [{i, k, c, a, p}], p the outline in cm"""
  try:
    dt = (time.monotonic() if now is None else now) - told["t"]
    if not 0 <= dt < SHOWN_S:
      return []
    way, turn, out = told["speed"] * dt, told["turn"] * dt, []
    c, s, dx, dy = math.cos(turn), math.sin(turn), 100 * way * math.cos(turn / 2), 100 * way * math.sin(turn / 2)
    for one in told["marks"]:
      p = []
      for x, y in zip(one["p"][::2], one["p"][1::2], strict=True):
        x, y = x - dx, y - dy
        p += [round(c * x + s * y), round(c * y - s * x)]
      if max(p[::2]) > -1200:
        out.append({**one, "p": p})
    return out
  except (KeyError, TypeError, ValueError):
    return []


def packet_posts(told, now=None):
  """the posts on the lines for the packet, moved on in the same way: [{i, x, y, h, o, a}], cm"""
  try:
    dt = (time.monotonic() if now is None else now) - told["t"]
    if not 0 <= dt < SHOWN_S:
      return []
    way, turn, out = told["speed"] * dt, told["turn"] * dt, []
    c, s, dx, dy = math.cos(turn), math.sin(turn), 100 * way * math.cos(turn / 2), 100 * way * math.sin(turn / 2)
    for one in told["posts"]:
      x, y = one["x"] - dx, one["y"] - dy
      if c * x + s * y > -1200:
        out.append({**one, "x": round(c * x + s * y), "y": round(c * y - s * x)})
    return out
  except (KeyError, TypeError, ValueError):
    return []


SUN_LOW = 2.0           # degrees: brake lamps are brighter than what the sky lights from here down
CAR_HALF, CAR_DEEP = 1.3, 1.5   # m: half as wide as a car with the guess where it is; so much nearer than its middle its back may be
POST_NEARER = 150       # cm a post has to have come nearer


def sun_height(wall):
  """degrees of the sun over the horizon in the middle of Korea at the time wall (s), as the HUD app's SunTimes.java"""
  d = wall / 86400 + 2440587.5 - 2451545.0
  g = math.radians(357.529 + .98560028 * d)
  q = 280.459 + .98564736 * d
  way = math.radians(q + 1.915 * math.sin(g) + .020 * math.sin(2 * g))
  tilt = math.radians(23.439 - .00000036 * d)
  east = math.atan2(math.cos(tilt) * math.sin(way), math.cos(way))
  north = math.asin(math.sin(tilt) * math.sin(way))
  hour = math.radians((18.697374558 + 24.06570982441908 * d) * 15 + 127.8) - east
  lat = math.radians(36.5)
  return math.degrees(math.asin(math.sin(lat) * math.sin(north) + math.cos(lat) * math.cos(north) * math.cos(hour)))


class RealPosts:
  """which of the posts are shown. In the dark none: what brake lamps light red (the feet of a guard rail) looks like orange posts,
  and by the picture alone they are not told apart. By day not those first seen where a car is (its upright tail lamps), nor
  those that have not come nearer yet"""
  def __init__(self):
    self.known = {}  # id: [how far off it was at first, clear of the cars once, when told last]

  def __call__(self, posts, cars, now=None, wall=None):
    """posts: packet_posts(); cars: (m ahead of the camera, m to the left) of everybody known"""
    now, out = time.monotonic() if now is None else now, []
    if sun_height(time.time() if wall is None else wall) < SUN_LOW:
      self.known.clear()
      return out
    for one in posts:
      x, y = one["x"] / 100, one["y"] / 100
      # a lamp is higher than a foot, so it seems to stand farther off in the same direction
      at_car = any(cx > 1 and x > cx - CAR_DEEP and abs(y - cy * x / cx) < CAR_HALF * x / cx for cx, cy in cars)
      seen = self.known.setdefault(one["i"], [one["x"], False, now])
      seen[0], seen[1], seen[2] = max(seen[0], one["x"]), seen[1] or not at_car, now
      if seen[1] and seen[0] - one["x"] >= POST_NEARER:
        out.append(one)
    self.known = {i: seen for i, seen in self.known.items() if now - seen[2] < 5}
    return out


REAL_POSTS = RealPosts()


def packet_sides(told, now=None):
  """the roads that go off for the packet, moved on in the same way: {s: [{i, a, n, f}], o, e}, cm, or None"""
  try:
    dt, sides = (time.monotonic() if now is None else now) - told["t"], told["sides"]
    if not 0 <= dt < SHOWN_S or not sides:
      return None
    way, turn = told["speed"] * dt, told["turn"] * dt
    c, s, dx, dy = math.cos(turn), math.sin(turn), 100 * way * math.cos(turn / 2), 100 * way * math.sin(turn / 2)

    def moved(p):
      return [round(v) for x, y in zip(p[::2], p[1::2], strict=True) for v in (c * (x - dx) + s * (y - dy), c * (y - dy) - s * (x - dx))]
    return {"s": [{**one, "n": moved(one["n"]), "f": moved(one["f"])} for one in sides["s"]],
            "o": [round(v - dx) for v in sides["o"]], "e": None if sides["e"] is None else round(sides["e"] - dx)}
  except (KeyError, TypeError, ValueError):
    return None


def packet_guides(told, now=None):
  """the colored bands on the road for the packet: [{i, c p pink or g green, y m to the left of the middle of our lane 17 m ahead, s how much
  farther to the left a metre, a}]. They go with the lane, so nothing has to be moved on"""
  try:
    dt = (time.monotonic() if now is None else now) - told["t"]
    return [{key: one[key] for key in "icysa"} for one in told["guides"]] if 0 <= dt < SHOWN_S else []
  except (KeyError, TypeError, ValueError):
    return []


def packet_paint(told, now=None):
  """how the four lane lines are painted, for the packet: "s" or "d" for each stripe, ":" and the color's letter, or None"""
  try:
    dt = (time.monotonic() if now is None else now) - told["t"]
    return told["paint"] if 0 <= dt < SHOWN_S and any(told["paint"]) else None
  except (KeyError, TypeError, ValueError):
    return None


def main():
  try:
    os.sched_setaffinity(0, {0, 1, 2, 3} & os.sched_getaffinity(0) or os.sched_getaffinity(0))
    os.nice(10)
  except (AttributeError, OSError):
    pass
  run()


if __name__ == "__main__":
  main()
