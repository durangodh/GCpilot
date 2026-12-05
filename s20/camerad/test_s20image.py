"""s20image: the lookup tables and the HAL copy with them (luma curve, paler colour, NV21 -> NV12 in one lookup)."""
import os, sys, tempfile, unittest
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s20image import DEFAULTS, ImageMatch, chroma_curve, luma_curve, pair_table, read_conf  # noqa: E402


class TestTables(unittest.TestCase):
  def test_curves(self):
    c = luma_curve(1.2)
    self.assertEqual((c[0], c[255]), (0, 255))       # black and white stay
    self.assertLess(c[128], 128)                      # mid tones darker
    self.assertTrue(np.all(np.diff(c.astype(int)) >= 0))
    k = chroma_curve(0.5)
    self.assertEqual((k[128], k[228], k[28]), (128, 178, 78))

  def test_pair_table_bytes(self):
    lo, hi = np.arange(256, dtype=np.uint8), (255 - np.arange(256)).astype(np.uint8)
    t = pair_table(lo, hi)
    w = np.array([0x1234], np.uint16)
    self.assertEqual(int(t[w][0]), ((255 - 0x12) << 8) | 0x34)
    self.assertEqual(int(pair_table(lo, hi, swap=True)[w][0]), (0x34 << 8) | (255 - 0x12))

  def test_day_night_and_off(self):
    m = ImageMatch(dict(DEFAULTS), nv21=True)
    ly0, luv0 = m.tables(0.0)
    ly1, _ = m.tables(1.0)
    self.assertIsNotNone(ly0)
    self.assertIsNotNone(luv0)
    mid = np.array([128 | (128 << 8)], np.uint16)
    self.assertLess(int(ly0[mid][0]) & 0xff, int(ly1[mid][0]) & 0xff)  # day gamma 1.2 darker than night 1.1
    self.assertIs(m.tables(0.01)[0], ly0)              # cached per tenth
    off = ImageMatch(dict(DEFAULTS, image=0), nv21=True)
    self.assertEqual(off.tables(0.5), (None, None))
    flat = ImageMatch(dict(DEFAULTS, ygamma_day=1.0, chroma_day=1.0), nv21=False)
    self.assertEqual(flat.tables(0.0), (None, None))

  def test_conf_file(self):
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
      f.write("# camera\nwidef=608\nchroma_day = 0.9\nygamma_night=x\nimage=0  # off\n")
    try:
      c = read_conf(f.name)
    finally:
      os.unlink(f.name)
    self.assertEqual(c["chroma_day"], 0.9)
    self.assertEqual(c["ygamma_night"], DEFAULTS["ygamma_night"])
    self.assertEqual(c["image"], 0.0)
    self.assertNotIn("widef", c)
    self.assertEqual(read_conf("/nonexistent/camera.conf"), DEFAULTS)


class TestHalFillMatched(unittest.TestCase):
  def test_fill_with_tables(self):
    try:
      from s20camerad import HalSource
      from halcam import Geometry
      from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
    except ImportError as e:
      raise unittest.SkipTest(f"s20camerad imports: {e}")
    W, H, stride, scan = 64, 48, 80, 52
    src = np.zeros(stride * scan * 3 // 2 + stride * 4, np.uint8)
    src[:stride * H].reshape(H, stride)[:, :W] = 128
    uv = src[stride * scan:stride * scan + stride * (H // 2)].reshape(H // 2, stride)
    uv[:, 0:W:2], uv[:, 1:W:2] = 228, 28  # V=228, U=28 (NV21)

    class FakeClient:
      def sync(self, f, start): pass
      def release(self, f): pass

    g = Geometry(out_w=68, out_h=40, cut_x=0, cut_y=4, cut_w=64, cut_h=40, off_x=2, off_y=0, focal=100.0, nv21=True, cam=0)
    hs = HalSource.__new__(HalSource)
    hs.client, hs.g = FakeClient(), g
    hs.stride, hs.y_height, hs.uv_height, hs.size = get_nv12_info(g.out_w, g.out_h)
    hs.uv_offset = hs.stride * hs.y_height
    hs.buf = np.zeros(hs.size, np.uint8)
    hs.y = hs.buf[:hs.stride * g.out_h].reshape(g.out_h, hs.stride)
    hs.uv = hs.buf[hs.uv_offset:hs.uv_offset + hs.stride * (g.out_h // 2)].reshape(g.out_h // 2, hs.stride)
    hs.y[:], hs.uv[:] = 16, 128
    hs.image = ImageMatch(dict(DEFAULTS, chroma_day=0.5, chroma_night=0.5, ygamma_day=2.0, ygamma_night=2.0), nv21=True)
    f = type("F", (), {})()
    f.idx, f.stride, f.height, f.uv_offset, f.data = 1, stride, H, stride * scan, memoryview(src.tobytes())
    f.exposure_ns, f.iso, f.night = 20_000_000, 800, 1.0
    hs.fill(f)
    self.assertEqual(hs.y[5, 10], 64)                                # 128 through gamma 2: 255 * 0.502^2
    self.assertEqual(list(hs.uv[0, 2:6]), [78, 178, 78, 178])        # U,V order, halfway to grey
    self.assertEqual(hs.y[10, 0], 16)
    self.assertEqual(hs.exposure, (20_000_000, 800, 1.0))


if __name__ == "__main__":
  unittest.main()
