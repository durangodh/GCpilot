#!/usr/bin/env python3
"""s20: the road camera recorded as video (the S20RoadVideo setting, while onroad).

The road frames openpilot gets (VisionIPC) go to the phone's hardware video encoder, in the camera bridge on the
Android side (s20/android/src/s20cam/Recorder.java, socket @s20cam-rec): it hands over shared memory with a few frame
slots, a frame is copied into a free slot and its slot number sent, and the slot comes back once the encoder has it.
No encoding on the CPU here. The middle 1920x1080 of the 1928x1208 frame is sent (the picture; the rest is the black
border the comma-like frame puts around it). The files, one a minute: the microSD card's GCpilot folder when a card is
in, else the chroot's /root/videos/road (Recorder.java).
"""
import mmap
import os
import select
import socket
import struct
import time

import numpy as np

SOCK = "\0s20cam-rec"
MAGIC = 0x56303253  # "S20V"
OUT_W, OUT_H = 1920, 1080
FPS = 20
RETRY_S = 5.0


def crop_box(width: int, height: int, w: int = OUT_W, h: int = OUT_H) -> tuple[int, int, int, int]:
  """the middle w x h of the frame (even, within it): x0, y0, w, h"""
  w, h = min(w, width) & ~1, min(h, height) & ~1
  return ((width - w) // 2) & ~1, ((height - h) // 2) & ~1, w, h


def frame_planes(data, width: int, height: int, stride: int, uv_offset: int, box) -> tuple[np.ndarray, np.ndarray]:
  """the NV12 frame's Y and UV planes, cut to box (views, no copy)"""
  x0, y0, w, h = box
  a = np.frombuffer(data, dtype=np.uint8)
  y = a[:stride * height].reshape(height, stride)[y0:y0 + h, x0:x0 + w]
  uv = a[uv_offset:uv_offset + stride * (height // 2)].reshape(height // 2, stride)[y0 // 2:(y0 + h) // 2, x0:x0 + w]
  return y, uv


class RecorderLink:
  """the camera bridge's encoder: shared memory slots in, slots back"""

  def __init__(self, w: int, h: int, fps: int, sock_name: str = SOCK, timeout: float = 5.0):
    self.w, self.h = w, h
    self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    self.s.settimeout(timeout)
    try:
      self.s.connect(sock_name)
      self.s.sendall(struct.pack("<5i", MAGIC, 0, w, h, fps))
      msg, fds = self._recv_fds(16)
    except Exception:
      self.s.close()
      raise
    magic, typ, slots, slot_size = struct.unpack("<4i", msg)
    if magic != MAGIC or typ != 2 or not fds or slot_size < w * h * 3 // 2 or slots <= 0:
      for fd in fds:
        os.close(fd)
      self.s.close()
      raise ConnectionError(f"roadvideo: bad reply from the camera bridge ({len(msg)} bytes, {len(fds)} fds)")
    try:
      self.mm = mmap.mmap(fds[0], slots * slot_size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    finally:
      for fd in fds:
        os.close(fd)
    # blocking from here on (MSG_DONTWAIT polls the releases: with a timeout set, Python would wait it out first)
    self.s.settimeout(None)
    self.timeout = timeout
    self.slots = [np.frombuffer(self.mm, dtype=np.uint8, count=w * h * 3 // 2, offset=i * slot_size) for i in range(slots)]
    self.free = set(range(slots))
    self.pending = b""
    self.sent = self.dropped = 0

  def _recv_fds(self, n: int) -> tuple[bytes, list[int]]:
    fds: list[int] = []
    msg = b""
    while len(msg) < n:
      m, anc, _flags, _addr = self.s.recvmsg(n - len(msg), socket.CMSG_SPACE(4 * 4))
      if not m:
        raise ConnectionError("roadvideo: camera bridge closed")
      msg += m
      for level, typ, data in anc:
        if level == socket.SOL_SOCKET and typ == socket.SCM_RIGHTS:
          fds += list(struct.unpack(f"<{len(data) // 4}i", data[:len(data) - len(data) % 4]))
    return msg, fds

  def _releases(self, block: bool = False):
    while True:
      if block and not select.select([self.s], [], [], self.timeout)[0]:
        return
      try:
        d = self.s.recv(4096, socket.MSG_DONTWAIT)
      except BlockingIOError:
        return
      if not d:
        raise ConnectionError("roadvideo: camera bridge closed")
      self.pending += d
      while len(self.pending) >= 8:
        magic, slot = struct.unpack("<2i", self.pending[:8])
        self.pending = self.pending[8:]
        if magic == MAGIC and 0 <= slot < len(self.slots):
          self.free.add(slot)
      if block:
        return

  def send(self, y: np.ndarray, uv: np.ndarray, ts_ns: int) -> bool:
    """one frame (Y h x w, UV h/2 x w); False: dropped (the encoder still has every slot)"""
    self._releases()
    if not self.free:
      self.dropped += 1
      return False
    slot = min(self.free)
    self.free.discard(slot)
    dst = self.slots[slot]
    dst[:self.w * self.h].reshape(self.h, self.w)[:] = y
    dst[self.w * self.h:].reshape(self.h // 2, self.w)[:] = uv
    self.s.sendall(struct.pack("<4iq", MAGIC, 1, slot, 0, int(ts_ns)))
    self.sent += 1
    return True

  def close(self):
    try:
      self.s.close()
    finally:
      self.slots = []
      try:
        self.mm.close()
      except (BufferError, ValueError):
        pass


def main():
  from msgq.visionipc import VisionIpcClient
  from openpilot.cereal.visionipc import VisionStreamType

  vipc = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_NARROW_ROAD, True)
  while not vipc.connect(False):
    time.sleep(0.1)
  box = crop_box(vipc.width, vipc.height)
  print(f"roadvideo: road {vipc.width}x{vipc.height} -> {box[2]}x{box[3]} at {box[0]},{box[1]}")
  link: RecorderLink | None = None
  t_retry = t_log = 0.0
  while True:
    buf = vipc.recv()
    if buf is None:
      continue
    now = time.monotonic()
    if link is None:
      if now - t_retry < RETRY_S:
        continue
      t_retry = now
      try:
        link = RecorderLink(box[2], box[3], FPS)
        print("roadvideo: recording")
      except (OSError, ConnectionError) as e:
        print(f"roadvideo: camera bridge not there ({e}), again in {RETRY_S:.0f} s")
        continue
    y, uv = frame_planes(buf.data, buf.width, buf.height, buf.stride, buf.uv_offset, box)
    try:
      link.send(y, uv, vipc.timestamp_sof)
    except (OSError, ConnectionError) as e:
      print(f"roadvideo: camera bridge gone ({e})")
      link.close()
      link = None
      continue
    if now - t_log > 60:
      print(f"roadvideo: {link.sent} frames sent, {link.dropped} dropped")
      t_log = now


if __name__ == "__main__":
  main()
