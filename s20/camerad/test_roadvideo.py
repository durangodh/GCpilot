import mmap
import os
import socket
import struct
import threading
import unittest

import numpy as np

from s20.camerad import roadvideo as rv


class FakeBridge:
  """Recorder.java's side of @s20cam-rec: shared memory, frames in, slots back (when told to)"""

  def __init__(self, name, slots=3):
    self.name, self.nslots = name, slots
    self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    self.srv.bind(name)
    self.srv.listen(1)
    self.frames = []
    self.release = threading.Event()
    self.release.set()
    self.t = threading.Thread(target=self.run, daemon=True)
    self.t.start()

  def run(self):
    c, _ = self.srv.accept()
    magic, typ, w, h, fps = struct.unpack("<5i", c.recv(20, socket.MSG_WAITALL))
    assert (magic, typ, fps) == (rv.MAGIC, 0, rv.FPS)
    size = w * h * 3 // 2
    fd = os.memfd_create("fake-rec")
    os.ftruncate(fd, size * self.nslots)
    mm = mmap.mmap(fd, size * self.nslots)
    c.sendmsg([struct.pack("<4i", rv.MAGIC, 2, self.nslots, size)], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("<i", fd))])
    os.close(fd)
    while True:
      m = c.recv(24, socket.MSG_WAITALL)
      if len(m) < 24:
        break
      magic, typ, slot, _, ts = struct.unpack("<4iq", m)
      self.frames.append((slot, ts, bytes(mm[slot * size:(slot + 1) * size])))
      self.release.wait(2)
      if self.release.is_set():
        c.sendall(struct.pack("<2i", rv.MAGIC, slot))
    c.close()


class TestRoadVideo(unittest.TestCase):
  def test_crop_box(self):
    self.assertEqual(rv.crop_box(1928, 1208), (4, 64, 1920, 1080))
    self.assertEqual(rv.crop_box(1280, 720), (0, 0, 1280, 720))

  def test_frame_planes(self):
    w, h, stride = 8, 6, 12
    uv_off = stride * h
    data = np.arange(stride * h * 3 // 2, dtype=np.uint32).astype(np.uint8)
    y, uv = rv.frame_planes(data.tobytes(), w, h, stride, uv_off, (2, 2, 4, 2))
    np.testing.assert_array_equal(y, data[:stride * h].reshape(h, stride)[2:4, 2:6])
    np.testing.assert_array_equal(uv, data[uv_off:].reshape(h // 2, stride)[1:2, 2:6])

  def test_frames_through_shared_memory(self):
    name = f"\0s20rec-test-{os.getpid()}"
    br = FakeBridge(name, slots=2)
    w, h = 16, 8
    link = rv.RecorderLink(w, h, rv.FPS, sock_name=name)
    rng = np.random.default_rng(0)
    sent = []
    for i in range(4):
      y = rng.integers(0, 255, (h, w), dtype=np.uint8)
      uv = rng.integers(0, 255, (h // 2, w), dtype=np.uint8)
      self.assertTrue(link.send(y, uv, 1000 + i))
      sent.append(np.concatenate([y.ravel(), uv.ravel()]).tobytes())
      link._releases(block=True)  # the bridge hands the slot back
    for (slot, ts, got), want, i in zip(br.frames, sent, range(4), strict=True):
      self.assertEqual(ts, 1000 + i)
      self.assertEqual(got, want)
    # the encoder keeps both slots: the next frame is dropped, not written over one it still reads
    br.release.clear()
    self.assertTrue(link.send(y, uv, 2000))
    self.assertTrue(link.send(y, uv, 2001))
    self.assertFalse(link.send(y, uv, 2002))
    self.assertEqual(link.dropped, 1)
    link.close()

  def test_no_bridge(self):
    with self.assertRaises(OSError):
      rv.RecorderLink(16, 8, rv.FPS, sock_name=f"\0s20rec-none-{os.getpid()}")


if __name__ == "__main__":
  unittest.main()
