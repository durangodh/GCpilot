#!/usr/bin/env python3
"""
Traffic lights on the screen, display only: nothing here goes to the controls.

The road camera's upper middle (where the lights hang) goes through a small Korean traffic light
detector (s20/tld/tld_640.onnx, YOLOv8n 640, classes Green / Left / Red / Speed_Sign / Yellow) at most twice a
second. The light the screen shows is the one seen in at least 2 of the last 3 looks, written to /dev/shm/s20tld.json:
{t, color: red / yellow / green / "", left, score, ms, backend, err}. The onroad screen draws it at the top
middle and hides it when the file is over 4 s old. Runs only onroad with TldDisplay on (settings -> display).

CPU only, never the GPU: on the GPU next to the driving model it made the model drop frames and brought up
"locationd Temporary Error" (2026-12-10, gone with the display off). onnxruntime when it is installed, else the
driving model's tinygrad on the CPU (clang). One core (5: plannerd / radard, which run real-time and so always go
first) at the lowest priority, and it waits twice as long as a look took, so it uses at most half of that core.
"""
import json
import os
import time
from collections import deque
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parent / "tld_640.onnx"
OUT = os.path.join(os.getenv("S20_NAVI_DIR", "/dev/shm"), "s20tld.json")
SIZE = 640
MIN_INTERVAL = 0.5   # s between looks, at least; else twice the time a look took
CORE = 5
CLASSES = ("green", "left", "red", "sign", "yellow")
COLOR_IDS = (0, 2, 4)   # green, red, yellow
LEFT_ID = 1
CONF = 0.35
LEFT_CONF = 0.40
IOU = 0.5
VOTE_FRAMES, VOTE_NEED = 3, 2


def crop_rgb(data, width: int, height: int, stride: int, uv_offset: int) -> np.ndarray:
  """the upper middle of an NV12 frame (half the width, 3:4 of that high, from the top) as a 640x640 RGB
  float32 picture (1, 3, 640, 640) 0..1, letterboxed the way the model was trained (grey 114 above and below)"""
  cw = (width // 2) & ~1
  ch = (cw * 3 // 4) & ~1
  ch = min(ch, height & ~1)
  x0 = ((width - cw) // 2) & ~1
  out_h = int(round(SIZE * ch / cw))
  cols = x0 + (np.arange(SIZE) * cw // SIZE)
  rows = np.arange(out_h) * ch // out_h
  raw = np.frombuffer(data, dtype=np.uint8)
  y = raw[:stride * height].reshape(height, stride)[np.ix_(rows, cols)].astype(np.float32)
  uv = raw[uv_offset:uv_offset + stride * (height // 2)].reshape(height // 2, stride)[rows // 2]
  ucols = cols & ~1
  u = uv[:, ucols].astype(np.float32) - 128.0
  v = uv[:, ucols + 1].astype(np.float32) - 128.0
  img = np.full((3, SIZE, SIZE), 114.0, dtype=np.float32)
  top = (SIZE - out_h) // 2
  img[0, top:top + out_h] = y + 1.402 * v
  img[1, top:top + out_h] = y - 0.344136 * u - 0.714136 * v
  img[2, top:top + out_h] = y + 1.772 * u
  np.clip(img, 0.0, 255.0, out=img)
  img *= 1.0 / 255.0
  return img[None]


def _iou(box, boxes):
  x1 = np.maximum(box[0], boxes[:, 0])
  y1 = np.maximum(box[1], boxes[:, 1])
  x2 = np.minimum(box[2], boxes[:, 2])
  y2 = np.minimum(box[3], boxes[:, 3])
  inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
  area = (box[2] - box[0]) * (box[3] - box[1])
  areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
  return inter / np.maximum(area + areas - inter, 1e-6)


def decode(out: np.ndarray, conf: float = CONF):
  """the model's output0 (1, 9, 8400): 4 box values (cx, cy, w, h) + 5 class scores per anchor ->
  [(cls, score, x1, y1, x2, y2)] after per-class NMS, best first"""
  p = np.asarray(out, dtype=np.float32).reshape(9, -1).T
  scores = p[:, 4:]
  cls = scores.argmax(1)
  best = scores[np.arange(len(p)), cls]
  keep = best >= conf
  if not keep.any():
    return []
  p, cls, best = p[keep], cls[keep], best[keep]
  boxes = np.stack([p[:, 0] - p[:, 2] / 2, p[:, 1] - p[:, 3] / 2, p[:, 0] + p[:, 2] / 2, p[:, 1] + p[:, 3] / 2], 1)
  dets = []
  for c in np.unique(cls):
    idx = np.where(cls == c)[0]
    idx = idx[np.argsort(-best[idx])]
    while len(idx):
      i = idx[0]
      dets.append((int(c), float(best[i]), *map(float, boxes[i])))
      if len(idx) == 1:
        break
      idx = idx[1:][_iou(boxes[i], boxes[idx[1:]]) < IOU]
  dets.sort(key=lambda d: -d[1])
  return dets


def pick(dets):
  """(color, left, score) of the light to show: the surest colour light, bigger counting more up to 40 px wide
  (far ones are small and less sure); left when a left arrow is seen on it (or anywhere when no colour is)"""
  colors = [d for d in dets if d[0] in COLOR_IDS]
  lefts = [d for d in dets if d[0] == LEFT_ID and d[1] >= LEFT_CONF]
  main = max(colors, key=lambda d: d[1] * min(1.0, (d[4] - d[2]) / 40.0), default=None)
  if main is None:
    return "", bool(lefts), (lefts[0][1] if lefts else 0.0)
  mx1, my1, mx2, my2 = main[2:]
  pad = (mx2 - mx1) * 0.5
  left = any(mx1 - pad <= (d[2] + d[4]) / 2 <= mx2 + pad and my1 - pad <= (d[3] + d[5]) / 2 <= my2 + pad for d in lefts)
  return CLASSES[main[0]], left, main[1]


class Vote:
  """what was seen in at least VOTE_NEED of the last VOTE_FRAMES frames, so one wrong frame does not flicker"""
  def __init__(self):
    self.colors = deque(maxlen=VOTE_FRAMES)
    self.lefts = deque(maxlen=VOTE_FRAMES)

  def update(self, color: str, left: bool):
    self.colors.append(color)
    self.lefts.append(left)
    shown = ""
    for c in ("red", "yellow", "green"):
      if self.colors.count(c) >= VOTE_NEED:
        shown = c
    return shown, sum(self.lefts) >= VOTE_NEED


def write(state: dict):
  try:
    with open(OUT + ".tmp", "w") as f:
      json.dump({"t": time.time(), **state}, f)
    os.replace(OUT + ".tmp", OUT)
  except OSError:
    pass


def load_runner():
  """(name, run(img) -> output0 numpy) with onnxruntime when it is there, else tinygrad"""
  try:
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = 1  # one core (CORE)
    so.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(MODEL), so, providers=["CPUExecutionProvider"])
    return "onnxruntime", lambda img: sess.run(None, {"images": img})[0]
  except ImportError:
    pass

  # the driving model's pinned tinygrad, but on the CPU (its tinygrad_setup would pick the GPU)
  import sys
  runtime = Path(__file__).resolve().parents[2] / "selfdrive" / "modeld" / "runners" / "tinygrad_runtime"
  if str(runtime) not in sys.path:
    sys.path.insert(0, str(runtime))
  os.environ["DEV"] = "CPU"
  for key in ("IMAGE", "FLOAT16", "NOLOCALS", "QCOM", "GPU"):
    os.environ.pop(key, None)
  from tinygrad import Tensor, TinyJit, Device
  from tinygrad.nn.onnx import OnnxRunner
  model = OnnxRunner(str(MODEL))

  @TinyJit
  def jit(x):
    return model({"images": x})["output0"].realize()

  return f"tinygrad {Device.DEFAULT}", lambda img: jit(Tensor(img)).numpy()


def main():
  from msgq.visionipc import VisionIpcClient, VisionStreamType
  try:
    if CORE < (os.cpu_count() or 0):
      os.sched_setaffinity(0, {CORE})
  except (OSError, AttributeError):
    pass
  try:
    os.nice(19)  # after everything else
  except OSError:
    pass

  backend, err = "", ""
  try:
    backend, run = load_runner()
  except Exception as e:  # shown on the screen as an error light, the drive goes on without it
    err = f"{type(e).__name__}: {e}"[:200]
    while True:
      write({"color": "", "left": False, "score": 0.0, "ms": 0, "backend": backend, "err": err})
      time.sleep(1.0)

  client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_ROAD, True)
  vote = Vote()
  next_at = 0.0
  while True:
    if not client.is_connected():
      client.connect(False)
      time.sleep(0.2)
      continue
    buf = client.recv(100)
    now = time.monotonic()
    if buf is None or now < next_at:
      continue
    t0 = now
    try:
      img = crop_rgb(buf.data, buf.width, buf.height, buf.stride, buf.uv_offset)
      color, left, score = pick(decode(run(img)))
      err = ""
    except Exception as e:
      color, left, score, err = "", False, 0.0, f"{type(e).__name__}: {e}"[:200]
    took = time.monotonic() - t0
    next_at = time.monotonic() + max(MIN_INTERVAL, 2.0 * took)
    shown, shown_left = vote.update(color, left)
    write({"color": shown, "left": shown_left, "score": round(score, 2), "ms": int(took * 1000),
           "backend": backend, "err": err})


if __name__ == "__main__":
  main()
