"""selfdrive/modeld/parallax: its forecast on the phone, and what it sees and hears"""
import json
import zlib
from pathlib import Path

import numpy as np
from openpilot.selfdrive.modeld.parallax import PARALLAX_SHA, WIDTH
from openpilot.selfdrive.modeld.parallax.drive import SideView
from openpilot.selfdrive.modeld.parallax.network import Frame, ParallaxDrive

rng = np.random.default_rng(3)


def row():
  return rng.normal(0., .5, WIDTH).astype(np.float32)


def frame(output, frame_id, views=(None, None)):
  return Frame(output, frame_id, 10 ** 9 + frame_id * 50_000_000, 10., 0., strips=views[0], wide=views[1])


def drive(px, frames, first=10, views=(None, None), audio=None):
  return [px.update(frame(row(), first + i, views), audio) for i in range(frames)]


def test_a_forecast_after_its_first_frames():
  px = ParallaxDrive()
  out = drive(px, 60)
  assert out[:30] == [None] * 30 and all(f is not None for f in out[35:])
  assert all(-3.5 <= f.accel <= 2. and np.isfinite(f.curvature) for f in out[35:])


def test_a_late_answer_or_one_missing_frame_goes_on():
  px, last = ParallaxDrive(), row()
  drive(px, 60)
  assert px.update(frame(last, 70)) is not None
  assert px.update(frame(last, 71)) is not None  # the same row again
  assert px.update(frame(row(), 73)) is not None


def test_starts_over_without_the_big_model():
  px = ParallaxDrive()
  drive(px, 60)
  assert px.update(frame(None, 70)) is None
  assert drive(px, 20, first=71) == [None] * 20
  assert px.update(frame(row()[:18452], 91)) is None  # another model on the server


def test_an_error_does_not_reach_the_driving_model():
  px = ParallaxDrive()
  drive(px, 60)
  bad = row()
  bad[5000] = np.nan
  assert px.update(frame(bad, 70)) is None
  assert px.retry_at > 0


def test_the_jetson_script_makes_the_model_that_is_expected():
  head, _ = zlib.decompress((Path(__file__).parents[3] / 's20/jetson/parallax_model.patch').read_bytes()).split(b'\n', 1)
  assert json.loads(head)['result'] == PARALLAX_SHA


def same_drive(**kw):
  """the forecasts of one drive"""
  global rng
  rng = np.random.default_rng(3)
  return [f.accel for f in drive(ParallaxDrive(), 60, **kw)[35:]]


def test_the_sides_and_the_sound_count():
  plain = same_drive()
  assert same_drive() == plain
  strips, wide = (rng.integers(0, 255, shape, np.uint8) for shape in ((2, 80, 80), (80, 304)))
  sides = same_drive(views=(strips, wide))
  assert sides != plain
  assert same_drive(views=(strips, 255 - wide)) != sides
  sound = rng.normal(-5., 2., (16, 128)).astype(np.float32), np.ones(16, bool)
  assert same_drive(audio=sound) != plain
  assert same_drive(audio=(sound[0], np.zeros(16, bool))) == plain  # nothing heard


def test_the_side_views():
  class Buf:
    width, height, stride = 1920, 1440, 1984
    data = np.full(1984 * 1440 * 3 // 2, 128, np.uint8)
  luma = Buf.data[:1984 * 1440].reshape(1440, 1984)
  luma[:, :960], luma[:, 960:] = 60, 200
  strips, wide = SideView().read(Buf, np.array([[716., 0., 956.], [0., 716., 749.], [0., 0., 1.]]), np.zeros(3))
  assert strips.shape == (2, 80, 80) and strips.dtype == np.uint8
  assert strips[0, 40, -1] < 70 < 190 < strips[1, 40, 0]
  assert wide.shape == (80, 304) and wide.dtype == np.uint8 and wide[40, 140] < 70 < 190 < wide[40, 164]
  assert strips[0, 40, 0] == strips[1, 40, -1] == 0  # past the picture's edge


def test_a_side_view_that_fails_is_left_out():
  side = SideView()
  assert side.read(None, np.eye(3), np.zeros(3)) == (None, None) and side.retry_at > 0
