"""closest_frame: pairing the wide camera's frames with the road frames when both cameras run at once."""
import os, sys, threading, time, unittest
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class FakeRing:
  """latest_id / read like ring.Ring, 4 slots; frames (id, sensor_ts, written, data)"""
  def __init__(self):
    self.frames = []

  def add(self, ts):
    self.frames.append((len(self.frames), ts, ts, b"x"))

  def latest_id(self):
    return len(self.frames) - 1

  def sensor_ts(self, fid):
    if fid < 0 or fid >= len(self.frames) or fid < len(self.frames) - 4:
      return None
    return self.frames[fid][1]

  def read(self, fid):
    if fid < 0 or fid >= len(self.frames) or fid < len(self.frames) - 4:
      return None  # overwritten
    return self.frames[fid]

  def frame(self, fid):  # Ring.frame: a view instead of a copy
    return self.read(fid)


class TestClosestFrame(unittest.TestCase):
  def setUp(self):
    try:
      from s20camerad import closest_frame
    except ImportError as e:  # needs openpilot's messaging / visionipc
      raise unittest.SkipTest(f"s20camerad imports: {e}")
    self.closest = closest_frame

  def test_picks_the_nearest_of_the_last_frames(self):
    r = FakeRing()
    for ts in (0, 33_000_000, 66_000_000, 100_000_000):
      r.add(ts)
    self.assertEqual(self.closest(r, 70_000_000, wait=0)[1], 66_000_000)
    self.assertEqual(self.closest(r, 90_000_000, wait=0)[1], 100_000_000)

  def test_waits_for_a_newer_closer_frame(self):
    r = FakeRing()
    r.add(0)
    r.add(33_000_000)
    threading.Timer(0.01, lambda: r.add(66_000_000)).start()
    t0 = time.monotonic()
    self.assertEqual(self.closest(r, 60_000_000, wait=0.2)[1], 66_000_000)
    self.assertLess(time.monotonic() - t0, 0.15)  # stops as soon as a frame at or after ts came

  def test_gives_up_after_wait(self):
    r = FakeRing()
    r.add(0)
    t0 = time.monotonic()
    self.assertEqual(self.closest(r, 50_000_000, wait=0.03)[1], 0)
    self.assertLess(time.monotonic() - t0, 0.2)

  def test_copies_only_the_chosen_frame(self):
    r = FakeRing()
    for ts in (0, 33_000_000, 66_000_000, 100_000_000):
      r.add(ts)
    reads = []
    orig = r.frame
    r.frame = lambda fid: reads.append(fid) or orig(fid)
    self.closest(r, 70_000_000, wait=0)
    self.assertEqual(reads, [2])

  def test_empty_ring(self):
    self.assertIsNone(self.closest(FakeRing(), 1, wait=0))


class TestRingFrame(unittest.TestCase):
  """Ring.frame / intact on a real ring file (the layout RingWriter.java writes)"""
  def test_view_and_intact(self):
    import struct, tempfile
    import numpy as np
    from ring import Ring, HEADER, MAGIC
    w, h, slots = 64, 32, 4
    size = w * h * 3 // 2
    with tempfile.NamedTemporaryFile(suffix=".ring", delete=False) as f:
      buf = bytearray(HEADER + slots * size)
      struct.pack_into("<6I", buf, 0, MAGIC, 1, w, h, size, slots)
      struct.pack_into("<QfI", buf, 24, 6, 2648.0, 2)  # latest frame id 5
      for fid in (2, 3, 4, 5):
        struct.pack_into("<4Q", buf, 64 + 32 * (fid % slots), fid + 1, fid, 1000 + fid, 2000 + fid)
        buf[HEADER + (fid % slots) * size:HEADER + (fid % slots + 1) * size] = bytes([fid]) * size
      f.write(buf)
    try:
      r = Ring(f.name)
      fid, ts, written, view = r.frame(5)
      self.assertEqual((fid, ts, written), (5, 1005, 2005))
      self.assertIsInstance(view, np.ndarray)
      self.assertEqual(view.size, size)
      self.assertTrue((view == 5).all())
      self.assertTrue(r.intact(5))
      self.assertIsNone(r.frame(1))  # overwritten by frame 5 (same slot)
      self.assertFalse(r.intact(1))
      self.assertEqual(r.read(4)[3], bytes([4]) * size)
    finally:
      os.unlink(f.name)


class TestHalSource(unittest.TestCase):
  """HAL bridge mode: a dma-buf frame (NV21, padded rows) cut into the comma-like frame as NV12 in VisionIPC layout"""
  def test_fill_cuts_places_and_swaps_chroma(self):
    try:
      import numpy as np
      from s20camerad import HalSource
      from halcam import Geometry
      from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    except ImportError as e:
      raise unittest.SkipTest(f"s20camerad imports: {e}")
    W, H, stride, scan = 64, 48, 80, 52  # capture with padded rows / rows before the chroma
    src = np.zeros(stride * scan * 3 // 2 + stride * 4, np.uint8)
    y = src[:stride * H].reshape(H, stride)
    y[:, :W] = np.arange(H)[:, None]  # luma = row number
    uv = src[stride * scan:stride * scan + stride * (H // 2)].reshape(H // 2, stride)
    uv[:, 0:W:2], uv[:, 1:W:2] = 200, 50  # V=200, U=50
    released = []

    class FakeClient:
      geometry = None
      def sync(self, f, start): pass
      def release(self, f): released.append(f.idx)

    g = Geometry(out_w=68, out_h=40, cut_x=0, cut_y=4, cut_w=64, cut_h=40, off_x=2, off_y=0, focal=100.0, nv21=True, cam=0)
    hs = HalSource.__new__(HalSource)
    hs.client, hs.g = FakeClient(), g
    hs.width, hs.height = g.out_w, g.out_h
    hs.stride, hs.y_height, hs.uv_height, hs.size = get_nv12_info(g.out_w, g.out_h)
    hs.uv_offset = hs.stride * hs.y_height
    hs.buf = np.zeros(hs.size, np.uint8)
    hs.y = hs.buf[:hs.stride * g.out_h].reshape(g.out_h, hs.stride)
    hs.uv = hs.buf[hs.uv_offset:hs.uv_offset + hs.stride * (g.out_h // 2)].reshape(g.out_h // 2, hs.stride)
    hs.y[:], hs.uv[:] = 16, 128
    f = type("F", (), {})()
    f.idx, f.stride, f.height, f.uv_offset, f.data = 5, stride, H, stride * scan, memoryview(src.tobytes())
    hs.fill(f)
    self.assertEqual(released, [5])
    self.assertEqual(hs.y[0, 2], 4)             # first frame row = capture row 4 (cut_y)
    self.assertEqual(hs.y[39, 65], 43)
    self.assertEqual(hs.y[10, 0], 16)           # left of the picture stays black
    self.assertEqual(list(hs.uv[0, 2:6]), [50, 200, 50, 200])  # NV12: U first
    self.assertEqual(hs.uv[0, 0], 128)

  def test_fill_into_visionipc_buffers(self):
    """use_vipc: frames cut straight into VisionIPC's buffers (one after the other), sent without a copy"""
    try:
      import numpy as np
      from s20camerad import HalSource, VIPC_BUFFERS
      from halcam import Geometry
      from msgq.visionipc import VisionIpcServer, VisionIpcClient
      from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    except ImportError as e:
      raise unittest.SkipTest(f"s20camerad imports: {e}")
    W, H, stride = 64, 48, 64

    class FakeClient:
      geometry = None
      def sync(self, f, start): pass
      def release(self, f): pass

    g = Geometry(out_w=68, out_h=48, cut_x=0, cut_y=0, cut_w=64, cut_h=48, off_x=2, off_y=0, focal=100.0, nv21=False, cam=0)
    hs = HalSource.__new__(HalSource)
    hs.client, hs.g, hs.stream = FakeClient(), g, 0
    hs.width, hs.height = g.out_w, g.out_h
    hs.stride, hs.y_height, hs.uv_height, hs.size = get_nv12_info(g.out_w, g.out_h)
    hs.uv_offset = hs.stride * hs.y_height
    name = f"s20camtest{os.getpid()}"
    server = VisionIpcServer(name)
    server.create_buffers_with_sizes(0, VIPC_BUFFERS, hs.width, hs.height, hs.size, hs.stride, hs.uv_offset)
    if not hasattr(server, "get_buffer"):
      raise unittest.SkipTest("msgq without get_buffer (msgq_s20.patch not built)")
    server.start_listener()
    self.assertTrue(hs.use_vipc(server))
    client = VisionIpcClient(name, 0, False)
    self.assertTrue(client.connect(True))
    seen = []
    for n in range(3):
      src = np.full(stride * H * 3 // 2, 30 + n, np.uint8)
      f = type("F", (), {})()
      f.idx, f.stride, f.height, f.uv_offset, f.data = 0, stride, H, stride * H, memoryview(src.tobytes())
      hs.fill(f)
      server.send_buffer(hs.vbuf, n, 1000 + n, 2000 + n)
      b = client.recv(1000)
      self.assertIsNotNone(b)
      a = np.frombuffer(b.data, np.uint8)
      y = a[:hs.stride * H].reshape(H, hs.stride)
      self.assertEqual((y[5, 10], y[5, 0], y[5, 67]), (30 + n, 16, 16))  # the picture, the black border either side
      self.assertEqual(a[hs.uv_offset], 128)
      self.assertEqual((client.frame_id, client.timestamp_sof), (n, 1000 + n))
      seen.append(b.idx)
    self.assertEqual(seen, [0, 1, 2])  # a new buffer each frame



class TestWideFor(unittest.TestCase):
  """the wide frame for a road frame: a late one does not hold the road frames back (modeld dropped frames)"""
  def setUp(self):
    try:
      from s20camerad import HalSource, wide_for
    except ImportError as e:
      raise unittest.SkipTest(f"s20camerad imports: {e}") from e
    from types import SimpleNamespace as NS
    self.wide_for, self.NS = wide_for, NS
    self.released = []
    released = self.released

    class Client:
      def __init__(self, frames):
        self.frames = list(frames)  # (arrives after s, sensor_ts)
        self.waited = 0.0
      def poll(self, wait):
        if self.frames and self.frames[0][0] <= self.waited + wait:
          return True
        self.waited += wait
        return False
      def recv(self):
        _, ts = self.frames.pop(0)
        return NS(sensor_ts=ts, frame_number=ts, data=NS(release=lambda: None))
      def release(self, f):
        released.append(f.sensor_ts)

    def source(frames):
      s = HalSource.__new__(HalSource)
      s.client, s.pending = Client(frames), None
      return s
    self.source = source

  def test_pair(self):
    w = self.wide_for(self.source([(0.003, 1_010_000_000)]), 1_000_000_000)
    self.assertEqual(w.sensor_ts, 1_010_000_000)

  def test_late_wide_does_not_wait(self):
    s = self.source([(0.060, 1_033_000_000)])  # comes 60 ms later
    self.assertIsNone(self.wide_for(s, 1_000_000_000))
    self.assertLessEqual(s.client.waited, 0.016)
    # it goes with the next road frame (50 ms later, 17 ms apart)
    s.client.waited = 0.0
    self.assertEqual(self.wide_for(s, 1_050_000_000, wait=0.1).sensor_ts, 1_033_000_000)

  def test_older_skipped_newer_kept(self):
    s = self.source([(0.0, 900_000_000), (0.0, 1_100_000_000)])
    self.assertIsNone(self.wide_for(s, 1_000_000_000))
    self.assertEqual(self.released, [900_000_000])
    self.assertEqual(s.pending.sensor_ts, 1_100_000_000)

  def test_queued_late_wide_is_given_back_for_the_closer_one(self):
    # a wide frame that missed the last road frame is still queued when this road frame's own one is in: the closer
    # one goes, the late one is given back (taken oldest first, it kept the wide stream a frame behind)
    s = self.source([(0.0, 1_960_000_000), (0.0, 2_003_000_000)])
    self.assertEqual(self.wide_for(s, 2_000_000_000).sensor_ts, 2_003_000_000)
    self.assertEqual(self.released, [1_960_000_000])

  def test_waits_for_a_closer_one_when_only_a_far_one_is_in(self):
    s = self.source([(0.0, 1_965_000_000), (0.005, 2_002_000_000)])  # 35 ms off now, a 2 ms one 5 ms later
    self.assertEqual(self.wide_for(s, 2_000_000_000).sensor_ts, 2_002_000_000)
    self.assertEqual(self.released, [1_965_000_000])

  def test_a_far_one_still_pairs_when_nothing_closer_comes(self):
    s = self.source([(0.0, 1_965_000_000)])
    self.assertEqual(self.wide_for(s, 2_000_000_000).sensor_ts, 1_965_000_000)


if __name__ == "__main__":
  unittest.main()


class TestRoadOnWide(unittest.TestCase):
  """no recent wide picture: the road picture goes on the wide stream (modeld never drops the road frame)"""

  class Src:
    def __init__(self, w, h, fill, vipc=None):
      self.width, self.height, self.size, self.stream = w, h, w * h * 3 // 2, 0
      self.buf = np.full(self.size, fill, np.uint8)
      self.vipc, self.vbuf = vipc, None

    def _views(self, buf):
      self.buf = buf

  def test_copies_the_road_picture(self):
    from s20camerad import road_on_wide
    road, wide = self.Src(8, 4, 200), self.Src(8, 4, 16)
    self.assertTrue(road_on_wide(road, wide))
    self.assertTrue((wide.buf == 200).all())

  def test_into_a_vipc_buffer(self):
    from s20camerad import road_on_wide
    class Buf:
      data = bytearray(48)
    class Vipc:
      def get_buffer(self, stream):
        return Buf()
    road, wide = self.Src(8, 4, 77), self.Src(8, 4, 16, Vipc())
    self.assertTrue(road_on_wide(road, wide))
    self.assertIsNotNone(wide.vbuf)
    self.assertTrue((np.frombuffer(wide.vbuf.data, np.uint8) == 77).all())

  def test_different_sizes_not_copied(self):
    from s20camerad import road_on_wide
    self.assertFalse(road_on_wide(self.Src(8, 4, 1), self.Src(4, 4, 2)))
