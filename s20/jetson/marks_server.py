#!/usr/bin/env python3
"""Runs on the Jetson: crosswalks, stop lines, arrows, the diamonds before a crosswalk, hatched ground and the pink and
green bands that lead to an exit, read off the road in the road camera's picture (road_marks/), for the HUD's picture
only. No neural network and no GPU: C++ and numpy on one processor core, at the lowest priority, so the driving model
does not notice it.

The phone (s20/hud/marks_link.py) sends ten times a second what the car did and what the driving model sees of the lanes,
and with every other one of them, once the car has gone a few metres on, the part of the picture with the road in it.

TCP, the phone connects. Frames both ways: 4 letters, uint32 length (big endian), the payload.
  phone:  MOVE uint32 length of a JSON, the JSON, and with a picture uint32 length of the first JPEG and two of them: the
          brightness, and at half its size the color, U above V
  Jetson: MARK JSON {"t": the moment, "marks": [{"i", "k", "c", "a", "p": [x, y, ...]}], a number that stays the same, the
          kind, its color, how much of it is there 0..1, and its outline in cm, x ahead of the camera, y to the left;
          "guides": [{"i", "c", "y", "s", "a"}]: the bands, p pink or g green, m to the left of the middle of our lane
          17 m ahead, and how much farther to the left a metre;
          "paint": of each of the model's four lines its stripes (s solid, d dashed) and color ("ss:y"), or null;
          "border": the yellow line ahead beyond which others come toward us, [[x...], [y to the left...]], or null;
          "posts": [{"i", "x", "y", "h", "o", "a"}]: posts on the lines, cm ahead, to the left and high, o 1 orange with
          white bands or 0 white};
          "sides": where other roads go off, None or {"s": [{"i", "a", "n": [x, y, ...], "f": [x, y, ...]}]: the kerb of each side road
          that is nearer to us and the farther one, from our own kerb round the corner, cm; "o": [from, to, ...]: where there
          no lane line is, cm ahead; "e": cm to where our own road ends, or null}}
          and in the phone's: "roads": {"t", "at": [[m ahead, [[direction, width, rank], ...], onward or null], ...]}: the
          junctions its road map has ahead of where the car was at t
          ERR1 a text
"""
import io
import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from road_marks import marks as road_marks

PORT = 5596
HEAD, LENGTH = struct.Struct(">4sI"), struct.Struct(">I")
MAX_PAYLOAD = 1 << 22
SILENT = 20.0      # s: the phone is gone without closing
TURNED = .002      # rad (and 2 cm of height) the camera may move before all is laid out anew
KINDS = {"crosswalk": "w", "stopLine": "s", "arrow": "a", "symbol": "d", "hatch": "h"}
FAR = 60.          # m
HATCHED = 45.      # m: farther ahead its stripes run into one another on the screen
STANDING = 40      # posts
SIDES, SIDES_FAR = 6, 90.  # side roads, and m ahead
MOST, STRIPES = 60, 50  # outlines in one answer, and as many more pieces of hatched ground


def numbers(value, *shape):
  """an array of that shape without anything that is no number"""
  out = np.array(value, float)
  if out.ndim != len(shape) or any(b not in (-1, a) for a, b in zip(out.shape, shape, strict=True)):
    raise ValueError(f"shape {out.shape}")
  if not np.isfinite(out).all() or not (np.abs(out) < 1e9).all():
    raise ValueError("no number")
  return out


class Finder:
  def __init__(self, lib):
    self.marks, self.angles, self.raw = road_marks.RoadMarks(lib), None, None

  def _to(self, t, speed, turn):
    marks = self.marks
    if marks.time is None or not 0 <= marks.time - t < 1:
      marks.move(t, speed, turn)
    else:
      marks.speed, marks.turn = speed, turn

  def hear(self, payload):
    """one message of the phone; returns the answer"""
    n, = LENGTH.unpack_from(payload)
    told, jpegs = json.loads(payload[LENGTH.size:LENGTH.size + n]), payload[LENGTH.size + n:]
    t, now = float(numbers([told["t"]], 1)[0]), (self.marks.speed, self.marks.turn)
    for at, speed, turn in numbers(told["ego"], -1, 3) if told["ego"] else ():
      now = float(speed), float(turn)
      if at <= t:
        self._to(float(at), *now)
    self._to(t, *now)
    model = told.get("model")
    if model is None:
      return {"t": t, "marks": [], "guides": []}
    x = numbers(model["x"], -1).astype(np.float32)
    lines, edges = numbers(model["lines"], 4, len(x)).astype(np.float32), numbers(model["edges"], 2, len(x)).astype(np.float32)
    probs, stds = numbers(model["probs"], 4).astype(np.float32), numbers(model["stds"], 2).astype(np.float32)
    if len(x) < 10 or not x[0] < 3 or not x[-1] > 50 or not (np.diff(x) > 0).all() or not (np.abs(lines[:, 0]) < 25).all():
      return {"t": t, "marks": [], "guides": []}
    if jpegs:
      self.look(told, jpegs, x, lines, probs, edges, stds)
    if self.marks.placed is None:  # it has seen nothing yet
      return {"t": t, "marks": [], "guides": []}
    if told.get("way") is not None:
      self.marks.means(numbers(told["way"], 2, -1))
    self.roads(told.get("roads"))
    self.marks.signal, self.marks.changes = int(told.get("signal", 0)), int(told.get("changes", 0))
    message = self.marks.message()
    return {"t": t, "marks": outlines(message), "guides": bands(message), "paint": paint(message), "border": border(message),
            "posts": posts(message), "sides": sides(message)}

  def roads(self, told):
    """the junctions that the phone's road map has ahead"""
    marks, all_ = self.marks, []
    if told is None or marks.time is None or not abs(marks.time - told["t"]) < 3:
      return
    way = marks.speed * (marks.time - told["t"])
    for s, arms, on in told["at"][:12]:
      arms = [(float(a), float(wide), int(rank)) for a, wide, rank in arms[:6]]
      if abs(s) < 1e3 and all(abs(a) < 4 and 2 < wide < 60 and 0 <= rank <= 5 for a, wide, rank in arms) and (on is None or abs(on) < 4):
        all_.append((s - way, arms, on))
    marks.tidy.crossroads.hear(all_, marks.tidy, marks)

  def look(self, told, jpegs, x, lines, probs, edges, stds):
    picture = told["picture"]
    width, height, top = (int(v) for v in numbers([*picture["size"], picture["top"]], 3))
    if not 640 <= width <= 2048 or not 480 <= height <= 1600 or width % 2 or height % 2 or top % 2 or not 0 <= top < height:
      raise ValueError(f"picture {width}x{height} from {top}")
    self.fill(jpegs, width, height, top, bool(picture.get("full", True)))
    focal, view = float(numbers([picture["focal"]], 1)[0]), numbers(picture["view"], 3, 4)
    if self.angles is None or np.abs(view - self.angles).max() > TURNED:
      self.angles = view
    lens = np.array([[focal, 0., width / 2], [0., focal, height / 2], [0., 0., 1.]])
    self.marks.place(self.angles, lens, width, height, width, width)
    cars = [(float(a), float(b)) for a, b in told.get("cars", ())]
    self.marks.see(self.raw, width * height, x, lines, probs, edges, stds, cars)

  def fill(self, jpegs, width, height, top, full):
    """the camera's NV12 picture; what was not sent, over the road, stays grey"""
    from PIL import Image
    n, = LENGTH.unpack_from(jpegs)
    y, uv = (Image.open(io.BytesIO(part)) for part in (jpegs[LENGTH.size:LENGTH.size + n], jpegs[LENGTH.size + n:]))
    rows = y.size[1]
    if y.mode != "L" or uv.mode != "L" or y.size[0] != width or top + rows > height or rows % 2 or uv.size != (width // 2, rows):
      raise ValueError(f"picture {y.mode} {y.size}, {uv.mode} {uv.size}")
    if self.raw is None or len(self.raw) != width * height * 3 // 2:
      self.raw = np.full(width * height * 3 // 2, 128, np.uint8)
      self.raw[:width * height] = 60
    y, uv = np.asarray(y), np.asarray(uv)
    if full:  # 0..255 -> 16..235, which is what the finder knows
      y, uv = TO_Y[y], TO_UV[uv]
    self.raw[top * width:(top + rows) * width] = y.ravel()
    color = self.raw[width * height:].reshape(height // 2, width)[top // 2:(top + rows) // 2]
    color[:, ::2], color[:, 1::2] = uv[:rows // 2], uv[rows // 2:]


TO_Y = np.round(np.arange(256) * 219 / 255 + 16).astype(np.uint8)
TO_UV = np.round((np.arange(256) - 128) * 224 / 255 + 128).astype(np.uint8)


def outlines(message):
  out, hatched = [], []
  for one in message["marks"]:
    kind = KINDS.get(one["kind"])
    xy = np.asarray(one["xy"], float).reshape(-1, 2)
    if kind is None or one["alpha"] <= .02 or len(xy) < 3 or xy[:, 0].min() > (HATCHED if kind == "h" else FAR) or xy[:, 0].max() < -12:
      continue
    (hatched if kind == "h" else out).append((float(xy[:, 0].min()), {"i": int(one["id"]), "k": kind, "c": one["color"][0], "a": round(float(one["alpha"]), 2),
                                                                      "p": np.round(xy * (100, -100)).astype(int).ravel().tolist()}))
  return [one for some, most in ((hatched, STRIPES), (out, MOST)) for _, one in sorted(some, key=lambda one: one[0])[:most]]


def bands(message):
  """the colored bands that lead to an exit, along the middle of a lane"""
  return [{"i": int(one["id"]), "c": one["color"][0], "y": -one["y"], "s": -one["lean"], "a": one["alpha"]}
          for one in message["guides"] if one["alpha"] > .02][:4]


STYLES = {"solid": "s", "dashed": "d", "doubleSolid": "ss", "solidDashed": "sd", "dashedSolid": "ds", "doubleDashed": "dd"}


def paint(message):
  """how the driving model's four lines are painted: stripes from left to right and color, None where that was not seen lately. Once it is
  sure how many lanes there are on both sides, it is known of all of them"""
  out, counted = [None] * 4, message["laneCount"] > 0
  for line in message["lines"]:
    if (line["seen"] or counted) and line["alpha"] > .3 and -1 <= line["place"] <= 2 and line["style"] in STYLES:
      out[line["place"] + 1] = STYLES[line["style"]] + ":" + line["color"][0]
  return out


def posts(message):
  """what stands on the lines"""
  told = [{"i": int(one["id"]), "x": round(100 * one["x"]), "y": round(-100 * one["y"]), "h": round(100 * one["height"]), "o": int(one["striped"]),
           "a": round(float(one["alpha"]), 2)} for one in message["posts"] if one["alpha"] > .02 and -12 < one["x"] < FAR]
  return sorted(told, key=lambda one: abs(one["x"]))[:STANDING]


def sides(message):
  """the roads that go off, where our lines are not there, and where our own road ends"""
  out, end = [], message.get("roadEnd") or 0.
  for one in message.get("sides", ()):
    near, far = (np.asarray(one[name], float).reshape(-1, 2) for name in ("near", "far"))
    if one["alpha"] > .02 and len(near) > 2 and len(far) > 2 and min(near[:, 0].min(), far[:, 0].min()) < SIDES_FAR:
      out.append({"i": int(one["id"]), "a": round(float(one["alpha"]), 2),
                  **{name: np.round(line * (100, -100)).astype(int).ravel().tolist() for name, line in (("n", near), ("f", far))}})
  if not out:
    return None
  out = sorted(out, key=lambda one: abs(one["n"][0]))[:SIDES]
  return {"s": out, "o": [round(100 * min(v, 200.)) for v in message.get("open", ())][:24], "e": round(100 * end) if end else None}


def border(message):
  """the yellow line that those who come toward us drive beyond: [x...], [y to the left...], or None. Only one that was seen: to go by the number
  of lanes would turn somebody round beside us whenever it is wrong"""
  way, wide = np.asarray(message.get("center") or (), float).reshape(-1, 2), message.get("laneWidth") or 0.
  yellow = [line["place"] for line in message["lines"] if line["color"] == "yellow" and line["place"] <= 0 and line["seen"] and line["alpha"] > .3]
  if len(way) < 2 or not wide or not yellow:
    return None
  way = way[(way[:, 0] > -1) & (way[:, 0] < 90)][::2]
  if len(way) < 2:
    return None
  return [way[:, 0].round(1).tolist(), (-way[:, 1] + (.5 - max(yellow)) * wide).round(2).tolist()]


def read(sock, n):
  data = bytearray()
  while len(data) < n:
    more = sock.recv(min(n - len(data), 1 << 18))
    if not more:
      raise ConnectionError("closed")
    data += more
  return bytes(data)


def send(sock, tag, payload):
  sock.sendall(HEAD.pack(tag, len(payload)) + payload)


def talk(sock, lib):
  finder, shown, heard, worked = Finder(lib), time.monotonic(), 0, 0.
  while True:
    tag, n = HEAD.unpack(read(sock, HEAD.size))
    if n > MAX_PAYLOAD:
      raise ConnectionError(f"{n} bytes")
    payload = read(sock, n)
    if tag != b"MOVE":
      continue
    begin = time.monotonic()
    try:
      answer = finder.hear(payload)
    except (ValueError, KeyError, TypeError, IndexError, OSError, struct.error, FloatingPointError, np.linalg.LinAlgError) as e:
      print(f"begins again: {e!r}", flush=True)
      finder = Finder(lib)
      send(sock, b"ERR1", repr(e).encode()[:300])
      continue
    send(sock, b"MARK", json.dumps(answer, separators=(",", ":")).encode())
    heard, worked = heard + 1, worked + time.monotonic() - begin
    if time.monotonic() - shown > 60:
      print(f"{heard} answers in {time.monotonic() - shown:.0f} s, {1000 * worked / heard:.0f} ms each, {len(answer['marks'])} marks", flush=True)
      shown, heard, worked = time.monotonic(), 0, 0.


def serve(lib, port, host="0.0.0.0", ready=None):
  """one phone at a time"""
  listener = socket.create_server((host, port), backlog=2)
  if ready is not None:
    ready(listener.getsockname()[1])
  while True:
    sock, address = listener.accept()
    with sock:
      sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
      sock.settimeout(SILENT)
      print(f"connected: {address[0]}", flush=True)
      try:
        talk(sock, lib)
      except (ConnectionError, TimeoutError) as e:
        print(f"gone: {e}", flush=True)


def main():
  os.nice(10)
  serve(road_marks.library(os.environ.get("MARKS_CORE")), PORT)


if __name__ == "__main__":
  main()
