#!/usr/bin/env python3
"""The cars, trucks, motorcycles and people around for the HUD app's 테슬라모드, found by the Jetson (s20/jetson/
cars_server.py) in the road camera's picture. For drawing only: nothing that drives reads it.

remote_hud.py runs this as a program of its own (Helper), onroad with a Jetson set (JetlinkAddress) and the HUD on, so a
fault here ends here. A small picture (640 wide, about 40 KB) goes to the Jetson up to six or seven times a second. The driving
model may be running on the same Jetson, and must not wait: everything is timed by modelV2, which comes when that model
has just finished a picture. Only then, and only while enough of the 50 ms until its next one is left, the Jetson is told
that its GPU is free for a part of the work (GO_1), or for as many as fit by what they took before. Too little time left:
that turn is given up, never the driving model's. Without a server on the Jetson it asks again once in a while and does nothing else.

Reads modelV2 and liveCalibration only (carState has many readers already): speed and turn are the model's own.
Writes CARS_FILE: {"t": monotonic s of the picture, "cars": [{id, kind, x, y (right), speed, across, faces}], "light":
{lamps, x, y} of the traffic light ahead (s20/jetson/lights.py) or null}
"""
import io
import json
import os
import select
import socket
import struct
import subprocess
import sys
import time

from s20.util import write_json

SHM = os.getenv("S20_NAVI_DIR", "/dev/shm")
CARS_FILE = os.path.join(SHM, "s20cars.json")
MARKS_FILE = os.path.join(SHM, "s20marks.json")  # marks_link.py's
PORT, PARTS = 5597, 4
WIDE, HIGH = 640, 384
HEAD, LENGTH = struct.Struct(">4sI"), struct.Struct(">I")
FRAME = 0.050           # s from one picture of the driving model to the next
LEFT = 0.002            # s that must be left of it for one part (about 4 ms; the next picture reaches the Jetson later still)
ROOMY = 0.018           # s left: the picture and the first part in one go
OPEN = 0.010            # s that the Jetson takes to open the picture, at most
SPREAD = 1.3            # times as long as it lately took a part may take
SLOW = 0.1              # how much of a shorter time goes in at each look: a longer one counts at once
EVERY = 0.14            # s from one picture to the next at least: every third one of the camera's, for which places.py was tuned
CONNECT_TIMEOUT, SEND_TIMEOUT, ANSWER_TIMEOUT = 1.0, 0.2, 3.0
RETRY, RETRY_MAX = 5.0, 60.0
HEIGHT = 1.22           # m, of the camera until the calibration tells
SHOWN_S = 0.9           # an answer is drawn for so long after its picture


# ---------- the picture ----------

def shrink(data, width, height, stride, uv_offset):
  """NV12 -> (JPEG, how many of the camera's pixels are one there, how many rows of it are left out at the top)"""
  from PIL import Image
  k = -(-width // WIDE)
  rows = height // k
  above = max(0, rows - HIGH) // 2  # as much over the horizon as under it: traffic lights hang high
  if width // k != WIDE or rows < HIGH:
    raise ValueError(f"camera {width}x{height}")
  raw = memoryview(data)
  y = Image.frombuffer("L", (stride, height), raw[:stride * height], "raw", "L", 0, 1).reduce(k, (0, above * k, WIDE * k, (above + HIGH) * k))
  uv = Image.frombuffer("LA", (stride // 2, height // 2), raw[uv_offset:uv_offset + stride // 2 * 2 * (height // 2)], "raw", "LA", 0, 1)
  uv = uv.resize((WIDE, HIGH), Image.Resampling.NEAREST, (0, above * k / 2, WIDE * k / 2, (above + HIGH) * k / 2))
  out = io.BytesIO()
  Image.merge("YCbCr", (y, *uv.split())).save(out, "JPEG", quality=82, subsampling=0)  # the lamps of a traffic light are few pixels of color
  return out.getvalue(), k, above


# ---------- what the driving model knows of the road ----------

def road_ahead(model, road_view, focal, size, t):
  """the JSON beside the picture"""
  import numpy as np
  xs, ys = np.array(model.position.x), np.array(model.position.y)
  told = {"t": t, "speed": round(float(model.velocity.x[0]), 3), "turn": round(-float(model.orientationRate.z[0]), 5),
          "view": np.round(road_view, 6).tolist(), "focal": round(float(focal), 2), "size": list(size), "full": True}
  if len(xs) == len(ys) > 9:
    told["way"] = [np.round(xs, 2).tolist(), np.round(-ys, 2).tolist()]
  lines, sure = list(model.laneLines)[1:3], np.array(list(model.laneLineProbs)[1:3], float) + .01
  if len(lines) == 2 == len(sure) and len(lines[0].x) == len(lines[0].z) == len(lines[1].z) > 9:
    height = (np.array([line.z for line in lines]) * sure[:, None]).sum(0) / sure.sum()  # down positive
    told["hill"] = [np.round(np.array(lines[0].x), 2).tolist(), np.round(height - height[0], 3).tolist()]
  return told


BORDER_S = 1.0


def center_line(now=None):
  """the yellow line that marks_link.py has from the Jetson, for the one that finds the cars: who is beyond it comes toward us. None: not
  known, or that program is switched off"""
  try:
    with open(MARKS_FILE) as f:
      told = json.load(f)
    age = (time.monotonic() if now is None else now) - told["t"]
    x, y = told["border"]
    return [x, y] if 0 <= age < BORDER_S and len(x) == len(y) > 1 else None
  except (OSError, KeyError, TypeError, ValueError):
    return None


class View:
  """how the camera sits over the road, from the calibration"""
  def __init__(self):
    self.of, self.view = None, None

  def get(self, sm):
    from openpilot.common.transformations.camera import get_view_frame_from_road_frame
    angles, height = (0., 0., 0.), HEIGHT
    if sm.seen["liveCalibration"]:
      c = sm["liveCalibration"]
      angles = tuple(c.rpyCalib) if len(c.rpyCalib) == 3 else angles
      height = c.height[0] if len(c.height) and 1. < c.height[0] < 2. else height
    of = *(round(a, 4) for a in angles), round(height, 3)
    if of != self.of:
      self.of, self.view = of, get_view_frame_from_road_frame(*angles, height)
    return self.view


# ---------- the Jetson ----------

def jetson_address():
  """the address of the Jetson that runs the driving model (설정 > Jetlink), or None"""
  from openpilot.common.params import Params
  from openpilot.selfdrive.modeld.remote_model import AUTO_ADDRESS, parse_address, wired_route
  address = parse_address(Params().get("JetlinkAddress") or "")
  if address is None:
    return None
  if address[0].lower() != AUTO_ADDRESS:
    return address[0]
  route = wired_route()
  return route["gateway"] if route else None


class Link:
  """one connection; nothing here waits for an answer"""
  def __init__(self, host, port=PORT):
    self.sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
    self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    self.sock.settimeout(SEND_TIMEOUT)
    self.heard = bytearray()

  def send(self, tag, payload=b""):
    self.sock.sendall(HEAD.pack(tag, len(payload)) + payload)

  def answer(self):
    """(tag, payload) when one is there, else None"""
    while len(self.heard) < HEAD.size or len(self.heard) < HEAD.size + HEAD.unpack_from(self.heard)[1]:
      if not select.select([self.sock], [], [], 0)[0]:  # (with a timeout set, recv would wait that long)
        return None
      more = self.sock.recv(1 << 16)
      if not more:
        raise ConnectionError("closed")
      self.heard += more
      if len(self.heard) > 1 << 20:
        raise ConnectionError("too much")
    tag, n = HEAD.unpack_from(self.heard)
    payload = bytes(self.heard[HEAD.size:HEAD.size + n])
    del self.heard[:HEAD.size + n]
    return tag, payload

  def close(self):
    self.sock.close()


class Looks:
  """One look after the other: a picture to the Jetson, its four parts, the answer"""
  def __init__(self, link, camera, write, clock=time.monotonic):
    self.link, self.camera, self.write, self.clock = link, camera, write, clock
    self.left, self.asked, self.given_up, self.answers = 0, None, 0, 0  # parts to run; when the last picture went
    self.last, self.took = -EVERY, None  # when the last picture went, answered or not; s that each part took lately

  def turn(self, spare, told):
    """the driving model has just finished a picture; spare: s until it begins the next; told(t): the JSON beside a picture"""
    self.listen()
    begin = self.clock()
    if self.left == 0 and self.asked is None:
      if 0 <= begin - self.last < EVERY:
        return
      seen = self.camera()
      if seen is None:
        return
      jpeg, k, above, at, t = seen
      text = json.dumps({**told(t), "k": k, "above": above}, separators=(",", ":")).encode()
      self.link.send(b"PIC1", LENGTH.pack(len(text)) + text + jpeg)
      self.asked, self.at, self.left = self.clock(), at, PARTS
      self.last = begin
      if spare < ROOMY:
        return
      if self.took is not None:  # (this one took its time as well)
        spare -= self.asked - begin + OPEN
    if self.left > 0:
      if spare < LEFT:
        self.given_up += 1
        return
      while self.left > 0:
        self.link.send(b"GO_1")
        self.left -= 1
        if self.took is None or self.left == 0:  # nothing is known yet: one at a time
          return
        spare -= SPREAD * self.took[PARTS - self.left - 1]
        if spare < LEFT + SPREAD * self.took[PARTS - self.left]:
          return

  def listen(self):
    while (heard := self.link.answer()) is not None:
      tag, payload = heard
      if tag == b"ERR1":
        raise ConnectionError(payload.decode("utf-8", "replace"))
      if tag == b"CAR1" and self.asked is not None:
        answer = json.loads(payload)
        self.write({"t": self.at, "cars": answer["cars"], "light": answer.get("light"), "ms": answer["ms"]})
        self.asked, self.answers = None, self.answers + 1
        took = [ms / 1000 for ms in answer["ms"]]
        if len(took) == PARTS:
          self.took = took if self.took is None else [max(new, old + SLOW * (new - old)) for new, old in zip(took, self.took, strict=True)]
    if self.asked is not None and self.left == 0 and self.clock() - self.asked > ANSWER_TIMEOUT:
      raise ConnectionError("no answer")


# ---------- the program ----------

class RoadCamera:
  def __init__(self):
    self.client = None

  def __call__(self):
    """(JPEG, k, above, monotonic s when it was taken, its own time) of the newest picture"""
    from msgq.visionipc import VisionIpcClient, VisionStreamType
    if self.client is None or not self.client.is_connected():
      self.client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_ROAD, True)
      if not self.client.connect(False):
        self.client = None
        return None
    buf = self.client.recv(60)
    if buf is None:
      return None
    t = self.client.timestamp_eof * 1e-9
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - t  # the camera's clock
    self.size = buf.width, buf.height
    jpeg, k, above = shrink(buf.data, buf.width, buf.height, buf.stride, buf.uv_offset)
    return jpeg, k, above, time.monotonic() - (age if 0 <= age < 1 else 0.1), t


def run(address=jetson_address, connect=Link, seconds=None):
  from cereal import messaging
  from openpilot.common.transformations.camera import DEVICE_CAMERAS, _npilot_config
  from openpilot.system.hardware import NPILOT
  focal = (_npilot_config() if NPILOT else DEVICE_CAMERAS[("tici", "ar0231")]).fcam.focal_length
  sm = messaging.SubMaster(["modelV2", "liveCalibration"], poll="modelV2")
  camera, view, looks = RoadCamera(), View(), None
  wait, retry_at, said, begun = RETRY, 0.0, None, time.monotonic()
  parent = os.getppid()
  while (seconds is None or time.monotonic() - begun < seconds) and os.getppid() == parent:
    sm.update(200)
    now = time.monotonic()
    if looks is None:
      if now < retry_at:
        continue
      retry_at = now + wait
      try:
        host = address()
        if host is None:
          raise ConnectionError("no Jetson on the cable")
        looks = Looks(connect(host), camera, lambda told: write_json(CARS_FILE, told))
        since, wait = now, RETRY
        print(f"cars: connected to the Jetson at {host}", flush=True)
      except Exception as e:
        wait = min(RETRY_MAX, 2 * wait)
        if str(e) != said:
          print(f"cars: {e}", flush=True)
          said = str(e)
      continue
    try:
      if sm.updated["modelV2"]:
        m = sm["modelV2"]
        spare = FRAME - m.modelExecutionTime - (now - sm.logMonoTime["modelV2"] * 1e-9)
        looks.turn(spare, lambda t, m=m: {**road_ahead(m, view.get(sm), focal, camera.size, t), "border": center_line()})
      else:
        looks.listen()
      if now - since > 60:
        print(f"cars: {looks.answers} answers in {now - since:.0f} s, {looks.given_up} turns left to the driving model", flush=True)
        since, looks.answers, looks.given_up = now, 0, 0
    except Exception as e:
      print(f"cars: {e!r}", flush=True)
      looks.link.close()
      looks, retry_at, said = None, now + wait, str(e)
      wait = min(RETRY_MAX, 2 * wait)


class Helper:
  """remote_hud's side: has the program run while it is wanted, and gives what it found last"""
  def __init__(self, module="s20.hud.cars_link", file=CARS_FILE):
    self.module, self.file = module, file
    self.process, self.retry_at, self.wait = None, 0.0, 10.0
    self.signature, self.told = None, None

  def keep(self, wanted):
    now = time.monotonic()
    if self.process is not None and (not wanted or self.process.poll() is not None):
      if self.process.poll() is None:
        self.process.kill()
        self.process.wait()
      else:
        print(f"{self.module}: ended with {self.process.returncode}", flush=True)
        self.retry_at, self.wait = now + self.wait, min(300.0, 2 * self.wait)
      self.process = None
    if wanted and self.process is None and now >= self.retry_at:
      try:
        self.process = subprocess.Popen([sys.executable, "-m", self.module], stdin=subprocess.DEVNULL)
      except OSError as e:
        print(f"{self.module}: {e}", flush=True)
        self.retry_at = now + 60.0

  def latest(self):
    try:
      st = os.stat(self.file)
      if (st.st_mtime_ns, st.st_ino) != self.signature:
        with open(self.file) as f:
          self.told = json.load(f)
        self.signature = st.st_mtime_ns, st.st_ino
    except (OSError, ValueError):
      return None
    return self.told


# a car the front radar has too: drawn once, from the radar, in the shape the camera knows
BUMPER = 1.6            # m from the camera to the front bumper (the HUD app's FRONT_X), where the radar's distances begin
DRIVES = 6.0            # m/s: nobody drives backwards that fast, so whoever does faces the way he goes
KIND = {"car": "c", "truck": "t", "moto": "m", "ped": "p"}
# the camera only guesses how far off he is, the radar measures it: of the distance, so far off the guess may be, nearer and farther; m aside; m/s
GUESS, GUESS_ASIDE, GUESS_SPEED = (.25, .30), 1.5, 5.0
# "a car" in the direction of a motorcycle, within m to either side of it and so many times as far off: a part of it, or who rides it
PART_ASIDE, PART_FAR = .7, (.7, 1.9)


def heading(one):
  """degrees: 0 our way, 180 toward us, 90 across to the right, -90 to the left"""
  faces = one["faces"]
  if faces and one["kind"] != "ped" and abs(one["speed"]) > DRIVES:
    faces = 1 if one["speed"] > 0 else -1  # the Jetson is slow to take back what it said first
  return 0 if faces > 0 else 180 if faces < 0 else 90 if one["across"] >= 0 else -90


def close_to(x, y, lead):
  """whether one who is there is the radar's car, as far as the places tell"""
  return abs(x - lead["d"] - BUMPER) < 2.5 + .18 * x and abs(y - lead["y"]) < 1.3 + .012 * x


def guessed(x, y, speed, lead, ego):
  """and whether he may be it where the camera's guess is far off: how far, as a part of the most it may be, or None. speed, ego: m/s"""
  far = lead["d"] + BUMPER
  if x < 5 or far < 5 or abs(y / x - lead["y"] / far) * min(x, far) > GUESS_ASIDE:
    return None
  off = (x - far) / max(x, far) / GUESS[x > far]
  if abs(off) > 1 or "v" in lead and abs(speed - ego - lead["v"] / 3.6) > GUESS_SPEED:
    return None
  return abs(off)


def part_of_motorcycle(x, y, bikes):
  return x > 0 and any(bx > 2 and PART_FAR[0] < x / bx < PART_FAR[1] and abs(y / x * bx - by) < PART_ASIDE for bx, by in bikes)


# who is half hidden behind another one, or cut off at the side of the picture, seems smaller and so farther off than he is, and in the same
# direction that is farther to the side: off the road. There he is taken to be as far off as the road is wide enough for him
SIDE_VIEW = .46         # of the way ahead to the side: from there on he may be cut off (the S20's main camera sees to .50)
HALF_CAR, OUT = 1.1, .3  # m: half of one; so far beyond the edge he may seem to be before anything is done
NEARER, BEHIND = .45, 4.0  # of the distance he is told at, the least; m behind the one who hides him
CLOSE = 15.0            # m: of one so near the network takes parts for others
EDGE_KNOWN = .4         # how sure the driving model is of the road's edge (1 - its deviation)


def edge_of(edges, side):
  """the packet's "edges": where the road ends on that side (1 left, -1 right), as a function of m ahead -> m to that side, or None"""
  try:
    edge = edges[0 if side > 0 else 1]
    p = [(float(x), side * float(y)) for x, y in edge["p"]]
    if edge["c"] < EDGE_KNOWN or len(p) < 2:
      return None
  except (IndexError, KeyError, TypeError, ValueError):
    return None

  def at(x):
    for (x0, y0), (x1, y1) in zip(p, p[1:], strict=False):
      if x <= x1:
        return y0 + (y1 - y0) * min(1., max(0., (x - x0) / max(.1, x1 - x0)))
    return p[-1][1]
  return at


def on_the_road(x, y, others, edges):
  """x, y (m to the left) of one who goes our way: nearer in the same direction where that is more likely. others: (x, y) of
  everybody. None: he would have to stand where the one before him does, so he is a part of that one (its cab, seen from the side)"""
  side = 1 if y > 0 else -1
  if x < 5 or (at := edge_of(edges, side)) is None or abs(y) + HALF_CAR < at(x) + OUT:
    return x, y
  before = [ox for ox, oy in others if 1 < ox < x - 2 and abs(oy / ox - y / x) < HALF_CAR / ox + HALF_CAR / x]
  if not before and (abs(y) + HALF_CAR) / x < SIDE_VIEW:
    return x, y                          # seen as a whole: he does stand beside the road
  least = max(NEARER * x, min(before) + BEHIND if before else 0.)
  far = x
  while far > least:
    if abs(y) * far / x + HALF_CAR <= at(far):
      return far, y * far / x
    far -= .25
  return None if before and min(before) < CLOSE and least > NEARER * x else (x, y)


def packet_fields(told, leads, ego, now=None, edges=None):
  """told: CARS_FILE; leads: remote_hud's lead / lead2 (or None); ego: our speed, m/s. Returns ([cars], [each lead's kind or
  None]) for the packet: i id, k kind (c car, t truck or bus, m motorcycle or bicycle, p person), x m ahead of the camera and
  y m to the left as they are now, v km/h over the ground along our way, h which way it
  faces in degrees (0 ours, 180 toward us, 90 to the right, -90 to the left). edges: the packet's, see on_the_road()"""
  kinds, out = [None] * len(leads), []
  now = time.monotonic() if now is None else now
  try:
    age = now - told["t"]
    if not 0 <= age < SHOWN_S:
      return [], kinds
    there = [(one, one["x"] + (one["speed"] - ego) * age, -(one["y"] + one["across"] * age)) for one in told["cars"]]
    bikes, rest = [(x, y) for one, x, y in there if one["kind"] == "moto"], []
    for one, x, y in there:
      same = None
      for i, lead in enumerate(leads):
        if lead is not None and one["kind"] != "ped" and close_to(x, y, lead):
          same = i
      if same is None:
        rest.append((one, x, y))
      elif kinds[same] is None or one["kind"] == "moto":  # (a car as well where a motorcycle is: a part of it)
        kinds[same] = KIND[one["kind"]]
    for i, lead in enumerate(leads):  # a car of the radar's that nobody is close to: the one whose distance is guessed badly. One at most
      if lead is None or kinds[i] is not None:
        continue
      near = [(off, one["id"]) for one, x, y in rest if one["kind"] != "ped" and (off := guessed(x, y, one["speed"], lead, ego)) is not None]
      if near:
        he = min(near)[1]
        kinds[i] = next(KIND[one["kind"]] for one, _x, _y in rest if one["id"] == he)
        rest = [who for who in rest if who[0]["id"] != he]
    everybody = [(lead["d"] + BUMPER, lead["y"]) for lead in leads if lead is not None]
    for one, x, y in sorted(rest, key=lambda who: who[1]):  # the nearest first: where he is tells of those behind him
      if one["kind"] in ("car", "truck") and heading(one) == 0:
        place = on_the_road(x, y, everybody, edges)
        if place is None:
          continue
        x, y = place
      if one["kind"] != "ped":
        everybody.append((x, y))
      if x > -4 and not (one["kind"] in ("car", "truck") and part_of_motorcycle(x, y, bikes)):
        out.append({"i": int(one["id"]), "k": KIND[one["kind"]], "x": round(x, 1), "y": round(y, 2), "v": round(one["speed"] * 3.6),
                    "h": heading(one)})
  except (KeyError, TypeError, ValueError):
    return [], [None] * len(leads)
  out.sort(key=lambda one: abs(one["x"]))
  return out[:16], kinds


LIGHT_SHOWN_S = 1.2


def packet_light(told, ego, now=None):
  """the traffic light ahead for the packet: {"l": its lit lamps, 1 red, 2 yellow, 4 the left arrow, 8 green, "x": m ahead,
  about} or None"""
  try:
    light, age = told["light"], (time.monotonic() if now is None else now) - told["t"]
    if light is None or not 0 <= age < LIGHT_SHOWN_S or int(light["lamps"]) not in (1, 2, 4, 5, 8, 12):
      return None
    return {"l": int(light["lamps"]), "x": round(max(0., light["x"] - ego * age))}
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
