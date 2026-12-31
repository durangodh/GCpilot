"""selfdrive/modeld/parallax: its forecast on the phone, and what may come of it in the plan"""
import json
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.controls import plannerd
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_planner, moving_sm
from openpilot.selfdrive.modeld.parallax import PARALLAX_SHA, RECORD, SLOW_DOWN, WIDTH
from openpilot.selfdrive.modeld.parallax.drive import ParallaxDrive

rng = np.random.default_rng(3)


def row():
  return rng.normal(0., .5, WIDTH).astype(np.float32)


def drive(px, frames, first=10, **kw):
  out = []
  for i in range(frames):
    out.append(px.update(row(), first + i, 10 ** 9 + (first + i) * 50_000_000, 10., 0., False, False, **kw))
  return out


def test_a_forecast_after_its_first_frames():
  px = ParallaxDrive()
  out = drive(px, 60)
  assert out[:30] == [None] * 30 and all(f is not None for f in out[35:])
  assert all(-3.5 <= f.accel <= 2. and np.isfinite(f.curvature) for f in out[35:])


def test_a_late_answer_or_one_missing_frame_goes_on():
  px, last = ParallaxDrive(), row()
  drive(px, 60)
  assert px.update(last, 70, 10 ** 9 + 70 * 50_000_000, 10., 0., False, False) is not None
  assert px.update(last, 71, 10 ** 9 + 71 * 50_000_000, 10., 0., False, False) is not None  # the same row again
  assert px.update(row(), 73, 10 ** 9 + 73 * 50_000_000, 10., 0., False, False) is not None


def test_starts_over_without_the_big_model():
  px = ParallaxDrive()
  drive(px, 60)
  assert px.update(None, 70, 0, 10., 0., False, False) is None
  assert drive(px, 20, first=71) == [None] * 20
  assert px.update(row()[:18452], 91, 0, 10., 0., False, False) is None  # another model on the server


def test_an_error_does_not_reach_the_driving_model():
  px = ParallaxDrive()
  drive(px, 60)
  bad = row()
  bad[5000] = np.nan
  assert px.update(bad, 70, 10 ** 9 + 70 * 50_000_000, 10., 0., False, False) is None
  assert px.retry_at > 0


def test_the_jetson_script_makes_the_model_that_is_expected():
  head, _ = zlib.decompress((Path(__file__).parents[3] / 's20/jetson/parallax_model.patch').read_bytes()).split(b'\n', 1)
  assert json.loads(head)['result'] == PARALLAX_SHA


def plan(parallax_accel, v_ego=10., autospeed=True):
  planner = make_planner()
  planner.gap_read_t, planner.autospeed = 1e9, autospeed
  for _ in range(40):
    sm = moving_sm(False, v_ego)
    sm['radarState'].leadOne.status = False
    planner.update(sm, parallax_accel=parallax_accel)
  return planner.output_a_target


def test_it_only_slows_down():
  assert plan(-1.) == pytest.approx(-1.) and plan(None) > 0.
  assert plan(1.9) == plan(None)  # never more than the plan
  assert plan(-3.5) == pytest.approx(-2.)  # not harder than this by itself


def test_it_does_not_hold_the_car_or_drive_without_autospeed():
  assert plan(-1., v_ego=1.) == plan(None, v_ego=1.)
  assert plan(-1., autospeed=False) == plan(None, autospeed=False)


@pytest.mark.parametrize('mode, frame, valid, big, used', [
  (SLOW_DOWN, 99, True, True, True), (RECORD, 99, True, True, False), (SLOW_DOWN, 90, True, True, False),
  (SLOW_DOWN, 99, False, True, False), (SLOW_DOWN, 99, True, False, False)])
def test_what_reaches_the_plan(mode, frame, valid, big, used):
  class SM(dict):
    pass
  sm = SM(s20Parallax=SimpleNamespace(mode=mode, frameId=frame, accel=-1.), modelV2=SimpleNamespace(frameId=100, big=big))
  sm.valid = sm.alive = {'s20Parallax': valid}
  assert plannerd.parallax_accel(sm) == (-1. if used else None)
