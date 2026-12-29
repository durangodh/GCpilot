#!/usr/bin/env python3
"""Runs on the Jetson beside the driving model's server: finds the cars, trucks, motorcycles, bicycles and people in the
small road pictures the phone sends (s20/hud/cars_link.py) and answers where they stand (places.py). For the HUD's
picture only: nothing here reaches the driving model or the car.

The GPU belongs to the driving model. The network is cut into four parts of a few ms each (make_network.py), and one part
is run each time the phone says GO, which it does right after the driving model has finished a picture. Without a GO
nothing touches the GPU.

TCP, the phone connects. Frames both ways: 4 letters, uint32 length (big endian), the payload.
  phone:  PIC1 uint32 length of a JSON (what the car does and how the camera sits), the JSON, a JPEG of 640 x 384
          GO_1 nothing: the GPU is free now
  Jetson: CAR1 JSON {"t": the picture's time, "cars": [...], "light": the traffic light ahead (lights.py) or null,
          "ms": what the parts took}
          ERR1 a text

  cars_server.py            serve
  cars_server.py --build    make the engines for this Jetson's TensorRT (a few minutes; the car parked), and time them
  cars_server.py --onnx     serve with onnxruntime on the CPU (tests on a PC)
"""
import argparse
import ctypes
import io
import json
import math
import os
import socket
import struct
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lights
import places

PORT = 5597
WIDE, HIGH, PARTS = 640, 384, 4
HEAD, LENGTH = struct.Struct(">4sI"), struct.Struct(">I")
MAX_PAYLOAD = 1 << 20
SILENT = 20.0             # s: the phone is gone without closing
KINDS = "ped", "moto", "moto", "car", "truck"  # a person, a bicycle, a motorcycle, a car, a bus or a truck
LEAST = .25               # how sure the network must be to tell of one
SAME = .6                 # of their area two boxes have in common: the same one
MOST = 60                 # boxes
ENGINES = Path(os.environ.get("CARS_ENGINES") or HERE / "engines")
FREE_MB = 600             # left alone when less is free: the driving model comes first


# ---------- the network ----------

class Gpu:
  """The few calls into the graphics driver that are needed, so that nothing but TensorRT has to be installed"""
  def __init__(self):
    self.lib = ctypes.CDLL("libcuda.so.1")
    self.call("cuInit", 0)
    device, context = ctypes.c_int(), ctypes.c_void_p()
    self.call("cuDeviceGet", ctypes.byref(device), 0)
    self.call("cuDevicePrimaryCtxRetain", ctypes.byref(context), device)
    self.call("cuCtxSetCurrent", context)
    self.stream = ctypes.c_void_p()
    self.call("cuStreamCreate", ctypes.byref(self.stream), 0)

  def call(self, name, *args):
    code = getattr(self.lib, name)(*args)
    if code:
      raise RuntimeError(f"{name}: CUDA error {code}")

  def memory(self, nbytes):
    at = ctypes.c_uint64()
    self.call("cuMemAlloc_v2", ctypes.byref(at), ctypes.c_size_t(nbytes))
    return at.value

  def put(self, at, array):
    self.call("cuMemcpyHtoD_v2", ctypes.c_uint64(at), ctypes.c_void_p(array.ctypes.data), ctypes.c_size_t(array.nbytes))

  def get(self, array, at):
    self.call("cuMemcpyDtoH_v2", ctypes.c_void_p(array.ctypes.data), ctypes.c_uint64(at), ctypes.c_size_t(array.nbytes))

  def wait(self):
    self.call("cuStreamSynchronize", self.stream)


def engine_path(trt, part):
  return ENGINES / f"part{part}.trt{trt.__version__}.engine"


def build():
  import tensorrt as trt
  Gpu()
  ENGINES.mkdir(parents=True, exist_ok=True)
  log = trt.Logger(trt.Logger.ERROR)
  for part in range(1, PARTS + 1):
    print(f"part {part} of {PARTS} for TensorRT {trt.__version__} ...", flush=True)
    builder = trt.Builder(log)
    if int(trt.__version__.split(".")[0]) >= 11:  # every network is strongly typed there
      network = builder.create_network()
    else:
      network = builder.create_network(1 << int(trt.NetworkDefinitionCreationFlag.STRONGLY_TYPED))
    parser = trt.OnnxParser(network, log)
    if not parser.parse((HERE / "cars" / f"part{part}.onnx").read_bytes()):
      raise SystemExit("TensorRT cannot read the network: " + "; ".join(str(parser.get_error(i)) for i in range(parser.num_errors)))
    raw = builder.build_serialized_network(network, builder.create_builder_config())
    if raw is None:
      raise SystemExit("TensorRT cannot build the network")
    path = engine_path(trt, part)
    path.with_suffix(".tmp").write_bytes(bytes(raw))
    path.with_suffix(".tmp").replace(path)
  for old in ENGINES.glob("*.engine"):
    if f".trt{trt.__version__}." not in old.name:
      old.unlink()
  network = TensorRt()
  picture, times = np.full((3, HIGH, WIDE), 114, np.uint8), []
  for _ in range(60):
    network.start(picture)
    times.append([network.step() for _ in range(PARTS)])
  print("ms for each part: " + ", ".join(f"{1000 * v:.1f}" for v in np.median(times[10:], axis=0)), flush=True)


class TensorRt:
  def __init__(self):
    import tensorrt as trt
    missing = [path.name for path in (engine_path(trt, part) for part in range(1, PARTS + 1)) if not path.exists()]
    if missing:
      raise RuntimeError(f"no engine for TensorRT {trt.__version__}: run install_cars.sh again")
    self.gpu, self.log = Gpu(), trt.Logger(trt.Logger.ERROR)
    runtime = trt.Runtime(self.log)
    self.engines = [runtime.deserialize_cuda_engine(engine_path(trt, part).read_bytes()) for part in range(1, PARTS + 1)]
    self.contexts, there = [], {}
    for engine in self.engines:
      context = engine.create_execution_context()
      for name in self.names(engine):
        if name not in there:  # what one part tells the next stays on the GPU; 4 bytes are enough for any of them
          there[name] = self.gpu.memory(4 * math.prod(engine.get_tensor_shape(name)))
        context.set_tensor_address(name, there[name])
      self.contexts.append(context)
    self.there, self.part = there, PARTS
    self.input = np.zeros((1, 3, HIGH, WIDE), np.float32)
    self.output = np.zeros((1, sum(WIDE // s * (HIGH // s) for s in (8, 16, 32)), 11), np.float32)
    self.lights = np.zeros((1, 9, HIGH // lights.STEP, WIDE // lights.STEP), np.float32)
    for name, array in (("found", self.output), ("lights", self.lights)):
      if 4 * math.prod(next(e.get_tensor_shape(name) for e in self.engines if name in self.names(e))) != array.nbytes:
        raise RuntimeError(f"the network's {name} is of another size: run install_cars.sh again")
    self.start(np.full((3, HIGH, WIDE), 114, np.uint8))  # the first time takes longer
    for _ in range(PARTS):
      self.step()

  @staticmethod
  def names(engine):
    return [engine.get_tensor_name(i) for i in range(engine.num_io_tensors)]

  def start(self, picture):
    self.input[0] = picture
    self.part = 0

  def step(self):
    """the next part; how long it took, s"""
    begin = time.monotonic()
    if self.part == 0:
      self.gpu.put(self.there["yuv"], self.input)
    if not self.contexts[self.part].execute_async_v3(self.gpu.stream.value):
      raise RuntimeError("TensorRT cannot run the network")
    self.gpu.wait()
    self.part += 1
    if self.part == PARTS:
      self.gpu.get(self.output, self.there["found"])
      self.gpu.get(self.lights, self.there["lights"])
    return time.monotonic() - begin


class Onnx:
  """the same on a PC's processor, for the tests"""
  def __init__(self):
    import onnxruntime
    self.parts = [onnxruntime.InferenceSession(str(HERE / "cars" / f"part{part}.onnx"), providers=["CPUExecutionProvider"])
                  for part in range(1, PARTS + 1)]
    self.known, self.part, self.output, self.lights = {}, PARTS, None, None

  def start(self, picture):
    self.known, self.part = {"yuv": picture[None].astype(np.float32)}, 0

  def step(self):
    begin, one = time.monotonic(), self.parts[self.part]
    told = one.run(None, {i.name: self.known[i.name] for i in one.get_inputs()})
    self.known.update(zip((o.name for o in one.get_outputs()), told, strict=True))
    self.part += 1
    if self.part == PARTS:
      self.output, self.lights = self.known["found"], self.known["lights"]
    return time.monotonic() - begin


CELLS = np.concatenate([np.stack([*(a.ravel() for a in np.meshgrid(np.arange(WIDE // s), np.arange(HIGH // s))),
                                  np.full(WIDE // s * (HIGH // s), s)], 1) for s in (8, 16, 32)])


def boxes(found):
  """found: places x 11, what the network says: middle and size as parts of its cells, how sure it is of anything, of a
  person, a bicycle, a car, a motorcycle, a bus and a truck. Returns rows of kind, how sure, left, top, right, bottom."""
  sure = found[:, 5:] * found[:, 4:5]
  sure = np.stack([sure[:, 0], sure[:, 1], sure[:, 3], sure[:, 2], sure[:, 4:].max(1)], 1)
  vehicle = sure[:, 3] + sure[:, 4]  # it often cannot tell a van from a truck, but that there is one
  best = sure.argmax(1)
  value = np.where(best >= 3, np.minimum(vehicle, 1), sure.max(1))
  keep = np.flatnonzero((value >= LEAST) & np.isfinite(found).all(1))
  keep = keep[np.argsort(-value[keep], kind="stable")][:600]
  middle, size, cell = found[keep, :2], np.exp(np.minimum(found[keep, 2:4], 8)), CELLS[keep]
  at, size = (middle + cell[:, :2]) * cell[:, 2:], size * cell[:, 2:] / 2
  box, value, best = np.concatenate([at - size, at + size], 1), value[keep], best[keep]
  box[:, ::2], box[:, 1::2] = box[:, ::2].clip(0, WIDE), box[:, 1::2].clip(0, HIGH)
  area, out, family = (box[:, 2] - box[:, 0]) * (box[:, 3] - box[:, 1]), [], np.array([0, 1, 1, 2, 2])[best]
  left = area > 0
  while left.any() and len(out) < MOST:
    i = int(np.argmax(left))
    out.append(i)
    common = (np.minimum(box[i, 2:], box[:, 2:]) - np.maximum(box[i, :2], box[:, :2])).clip(0).prod(1)
    left &= ~((family == family[i]) & (common > SAME * (area + area[i] - common)))
    left[i] = False
  told = np.concatenate([best[out][:, None], value[out][:, None], box[out]], 1)
  # who sits on a motorcycle or a bicycle is no person that walks
  riders, bikes = [], [b for b in told if b[0] in (1, 2)]
  for i, one in enumerate(told):
    middle = (one[2] + one[4]) / 2
    under = [b for b in bikes if one[0] == 0 and b[2] - 2 < middle < b[4] + 2 and one[3] < b[5] and b[3] < one[5] + 2]
    if under:
      riders.append((i, min(under, key=lambda b: abs(b[5] - one[5]) + abs((b[2] + b[4]) / 2 - middle))))
  for i, b in riders:
    b[3] = min(b[3], told[i][3])
  return np.delete(told, [i for i, _ in riders], 0)


def picture_of(jpeg):
  """Y, U and V as the camera has them"""
  from PIL import Image
  image = Image.open(io.BytesIO(jpeg))
  if image.size != (WIDE, HIGH) or image.format != "JPEG":
    raise ValueError(f"picture {image.format} {image.size}")
  image.draft("YCbCr", image.size)
  if image.mode != "YCbCr":
    raise ValueError(f"picture {image.mode}")
  return np.asarray(image).transpose(2, 0, 1)


def for_network(yuv, full):
  """full: the camera uses 0..255; the network's first step takes 16..235"""
  if not full:
    return yuv
  return (np.stack([yuv[0] * (219 / 255) + 16, (yuv[1] - 128.) * (224 / 255) + 128, (yuv[2] - 128.) * (224 / 255) + 128]) + .5).astype(np.uint8)


# ---------- the phone ----------

def numbers(value, *shape):
  """an array of that shape without anything that is no number, or None"""
  try:
    out = np.array(value, float)
  except (TypeError, ValueError):
    return None
  good = out.ndim == len(shape) and all(b in (-1, a) for a, b in zip(out.shape, shape, strict=True))
  return out if good and np.isfinite(out).all() and (np.abs(out) < 1e9).all() else None  # a clock may be at days


class Finder:
  def __init__(self, network):
    self.network, self.cars, self.told, self.ms = network, places.Cars(), None, []
    self.reader, self.signal, self.seen = lights.Reader(), lights.Signal(), None

  def picture(self, payload):
    n, = LENGTH.unpack_from(payload)
    told = json.loads(payload[LENGTH.size:LENGTH.size + n])
    self.told, self.ms = None, []
    self.seen = picture_of(payload[LENGTH.size + n:])
    self.network.start(for_network(self.seen, told.get("full", True)))
    self.told = told

  def go(self):
    """the next part; the answer after the last one, else None"""
    if self.told is None:
      return None
    self.ms.append(round(1000 * self.network.step(), 1))
    if len(self.ms) < PARTS:
      return None
    told, self.told = self.told, None
    cars, light = self.where(told, boxes(self.network.output[0]), lights.decode(self.network.lights[0]))
    return {"t": told["t"], "cars": cars, "light": light, "ms": self.ms}

  def lamps(self, found):
    """what is lit in the lights found: [(how sure, lamps, x, y, width)]"""
    if not found:
      return []
    parts = [lights.cut(self.seen, *one[1:]) for one in found]
    out = []
    for one, part, told in zip(found, parts, self.reader(parts), strict=True):
      kind = int(told.argmax())
      lamps = lights.lamps_of(part, kind)
      if lamps and told[kind] >= lights.READ and one[0] * told[kind] >= lights.BOTH and lights.shines(part, lamps):
        out.append((one[0] * float(told[kind]), lamps, one[1], one[2], one[3]))
    return out

  def where(self, told, found, seen_lights=()):
    view, line = numbers(told["view"], 3, 4), numbers([told["t"], told["speed"], told["turn"], told["focal"], told["k"],
                                                       told["above"], *told["size"]], 8)
    if view is None or line is None:
      return [], None
    t, speed, turn, focal, k, above, width, height = line
    camera = places.Camera(view, focal, width, height)
    # what is cut off at the edge of the part we were sent goes on to the edge of the picture
    seen = [(KINDS[int(kind)], sure, left * k, (top + above) * k if top > 1 else 0., right * k,
             (bottom + above) * k if bottom < HIGH - 1 else height) for kind, sure, left, top, right, bottom in found]
    way, hill = numbers(told.get("way"), 2, -1), numbers(told.get("hill"), 2, -1)
    way = way if way is not None and way.shape[1] > 9 else None
    border = numbers(told["border"], 2, -1) if told.get("border") else None
    if border is not None and (border.shape[1] < 2 or not (np.diff(border[0]) > 0).all()):
      border = None
    light = self.signal.see(t, [(sure, lamps, u * k, (v + above) * k, w * k) for sure, lamps, u, v, w in self.lamps(seen_lights)], camera, way)
    try:
      return self.cars.see(t, seen, camera, speed, turn, way, border, hill if hill is not None and hill.shape[1] > 1 else None), light
    except np.linalg.LinAlgError:  # a box that fits nowhere
      self.cars = places.Cars()
      return [], light


def read(sock, n):
  data = bytearray()
  while len(data) < n:
    more = sock.recv(n - len(data))
    if not more:
      raise ConnectionError("closed")
    data += more
  return bytes(data)


def send(sock, tag, payload):
  sock.sendall(HEAD.pack(tag, len(payload)) + payload)


def talk(sock, network):
  finder, shown, looks = Finder(network), time.monotonic(), 0
  while True:
    tag, n = HEAD.unpack(read(sock, HEAD.size))
    if n > MAX_PAYLOAD:
      raise ConnectionError(f"{n} bytes")
    payload = read(sock, n)
    if tag == b"PIC1":
      try:
        finder.picture(payload)
      except (ValueError, KeyError, OSError, struct.error) as e:
        send(sock, b"ERR1", str(e).encode())
    elif tag == b"GO_1":
      answer = finder.go()
      if answer is not None:
        send(sock, b"CAR1", json.dumps(answer, separators=(",", ":")).encode())
        looks += 1
        if time.monotonic() - shown > 60:
          print(f"{looks} looks in {time.monotonic() - shown:.0f} s, the last one {answer['ms']} ms, {len(answer['cars'])} seen", flush=True)
          shown, looks = time.monotonic(), 0


def free_mb():
  with open("/proc/meminfo") as f:
    return next(int(line.split()[1]) // 1024 for line in f if line.startswith("MemAvailable:"))


def load(make):
  """(the network, "") or (None, why not)"""
  try:
    if free_mb() < FREE_MB:
      raise RuntimeError(f"only {free_mb()} MB are free")
    return make(), ""
  except Exception as e:
    print(f"no network: {e!r}", flush=True)
    return None, str(e) or repr(e)


def serve(make, port, host="0.0.0.0", ready=None):
  """one phone at a time"""
  network, why = load(make)  # at the start of the Jetson, before anybody drives
  listener = socket.create_server((host, port), backlog=2)
  if ready is not None:
    ready(listener.getsockname()[1])
  while True:
    sock, address = listener.accept()
    with sock:
      sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
      sock.settimeout(SILENT)
      try:
        if network is None:
          send(sock, b"ERR1", why.encode()[:300])
          network, why = load(make)
          continue
        print(f"connected: {address[0]}", flush=True)
        talk(sock, network)
      except (ConnectionError, TimeoutError) as e:
        print(f"gone: {e}", flush=True)


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument("--build", action="store_true")
  parser.add_argument("--onnx", action="store_true")
  parser.add_argument("--port", type=int, default=PORT)
  args = parser.parse_args()
  if args.build:
    build()
  else:
    serve(Onnx if args.onnx else TensorRt, args.port)


if __name__ == "__main__":
  main()
