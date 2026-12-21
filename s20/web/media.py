"""GC web's road camera preview, drive replay data and HTTP ranges."""
import io
import math
import re
import struct
import threading
import time
import zlib

FRAME_INTERVAL = 1 / 4       # at most 4 preview frames a second, made only while someone looks
PREVIEW_WIDTH = 640
MAX_LOG_BYTES = 64 * 1024 * 1024  # decompressed
MAX_REPLAY_SECONDS = 120     # a segment is a minute
START_SLACK_TICKS = 10        # 0.1 s ticks: messages stamped up to 1 s before the segment's first event count as at 0


def nv12_to_rgb(data, width: int, height: int, stride: int, uv_offset: int, out_width: int = PREVIEW_WIDTH):
  """a smaller RGB picture (numpy HxWx3 uint8) of an NV12 frame, by whole-pixel steps (no filtering: a preview)"""
  import numpy as np

  step = max(2, int(math.ceil(width / out_width)))
  step += step % 2  # even, so every kept pixel starts a 2x2 block that shares one U/V pair
  raw = np.frombuffer(data, dtype=np.uint8)
  rows, cols = np.arange(0, height, step), np.arange(0, width, step)
  y = raw[:stride * height].reshape(height, stride)[np.ix_(rows, cols)].astype(np.float32)
  uv = raw[uv_offset:uv_offset + stride * (height // 2)].reshape(height // 2, stride)[rows // 2]
  u = uv[:, cols].astype(np.float32) - 128.0
  v = uv[:, cols + 1].astype(np.float32) - 128.0
  rgb = np.empty(y.shape + (3,), dtype=np.float32)
  rgb[..., 0] = y + 1.402 * v
  rgb[..., 1] = y - 0.344136 * u - 0.714136 * v
  rgb[..., 2] = y + 1.772 * u
  return np.clip(rgb, 0, 255).astype(np.uint8)


def png(rgb) -> bytes:
  """PNG of an HxWx3 uint8 picture with the standard library only (when Pillow is not installed)"""
  h, w, _ = rgb.shape
  rows = b"".join(b"\x00" + rgb[i].tobytes() for i in range(h))

  def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)

  return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
          chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))


def encode(rgb) -> tuple[bytes, str]:
  try:
    from PIL import Image
  except ImportError:
    return png(rgb), "image/png"
  out = io.BytesIO()
  Image.fromarray(rgb).save(out, "JPEG", quality=60)
  return out.getvalue(), "image/jpeg"


class RoadPreview:
  """the road camera (VisionIPC "camerad" road stream, the phone ROM's npilot_camerad, as modeld reads it) as a picture, made on request at most every
  FRAME_INTERVAL; the camera connection is dropped again 3 s after the last request"""

  def __init__(self):
    self.lock = threading.Lock()
    self.client = None
    self.picture: tuple[bytes, str] | None = None
    self.made = 0.0
    self.requested = 0.0

  def expire(self) -> None:
    with self.lock:
      if self.client is not None and time.monotonic() - self.requested > 3:
        self.client = None
        self.picture = None

  def _capture(self):
    from msgq.visionipc import VisionIpcClient, VisionStreamType

    if self.client is None:
      client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_ROAD, True)
      if not client.connect(False):
        return None
      self.client = client
    buf = self.client.recv(100)
    if buf is None:
      return None
    return nv12_to_rgb(buf.data, buf.width, buf.height, buf.stride, buf.uv_offset)

  def frame(self) -> tuple[bytes, str] | None:
    with self.lock:
      now = time.monotonic()
      self.requested = now
      if self.picture is None or now - self.made >= FRAME_INTERVAL:
        rgb = self._capture()
        if rgb is not None:
          self.picture, self.made = encode(rgb), now
        elif now - self.made > 2:
          self.picture = None
      return self.picture


def media_range(header: str | None, size: int) -> tuple[int, int]:
  if not header:
    return 0, size
  match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", header)
  if not match or not size:
    raise ValueError("invalid range")
  first, last = match.groups()
  if not first:
    if not last or not int(last):
      raise ValueError("invalid suffix")
    return max(0, size - int(last)), size
  start = int(first)
  end = min(size, int(last) + 1) if last else size
  if start >= end:
    raise ValueError("invalid range")
  return start, end


def finite(value: float, scale: float = 1) -> float | None:
  return round(value * scale, 3) if math.isfinite(value) else None


def read_log(source) -> bytes:
  """a zstd (rlog.zst / qlog.zst), bz2 or plain log file object, decompressed, at most MAX_LOG_BYTES"""
  head = source.read(4)
  source.seek(0)
  if head[:3] == b"BZh":
    import bz2
    data = bz2.BZ2File(source).read(MAX_LOG_BYTES + 1)
  elif head == b"\x28\xb5\x2f\xfd":
    import zstandard
    with zstandard.ZstdDecompressor().stream_reader(source) as reader:
      data = reader.read(MAX_LOG_BYTES + 1)
  else:
    data = source.read(MAX_LOG_BYTES + 1)
  if len(data) > MAX_LOG_BYTES:
    raise ValueError("log too large")
  return data


def replay_data(data: bytes) -> dict:
  """speed, lead speed / distance, requested and actual acceleration every 0.1 s of a segment's log"""
  from cereal import log

  start = None
  wall = None
  points: dict[int, dict] = {}
  for event in log.Event.read_multiple_bytes(data):
    stamp = event.logMonoTime
    kind = event.which()
    if kind == "initData":
      # a later segment's initData is the route's, stamped minutes before this segment: the segment starts after it
      if wall is None and event.initData.wallTimeNanos:
        wall = event.initData.wallTimeNanos / 1e9
      continue
    if start is None:
      start = stamp
    if kind not in ("carState", "carControl", "radarState"):
      continue
    tick = (stamp - start) // 100_000_000
    if -START_SLACK_TICKS <= tick < 0:  # logged just before the first event (messages queued at the segment's start)
      tick = 0
    if not 0 <= tick < MAX_REPLAY_SECONDS * 10:
      continue
    point = points.setdefault(tick, {})
    if kind == "carState":
      point.update(speed=finite(event.carState.vEgo, 3.6), accel=finite(event.carState.aEgo))
    elif kind == "carControl":
      point["target"] = finite(event.carControl.actuators.accel)
    else:
      lead = event.radarState.leadOne
      point.update(leadSpeed=finite(lead.vLead, 3.6) if lead.status else None,
                   distance=finite(lead.dRel) if lead.status else None)
  if not points:
    raise ValueError("이 구간에 재생할 주행 데이터가 없습니다.")
  return {"points": [[tick / 10, points[tick]] for tick in sorted(points)], "wallTime": wall}
