import json

import numpy as np
import pytest

from s20.tld import tld


def _out(dets, n=8400):
  """an output0 (1, 9, n) with the given (cls, score, cx, cy, w, h) anchors, the rest empty"""
  o = np.zeros((9, n), dtype=np.float32)
  for i, (c, s, cx, cy, w, h) in enumerate(dets):
    o[:4, i] = (cx, cy, w, h)
    o[4 + c, i] = s
  return o[None]


def test_decode_nms_keeps_best_of_overlapping():
  dets = tld.decode(_out([(2, 0.9, 300, 200, 80, 30), (2, 0.6, 302, 201, 80, 30), (0, 0.5, 500, 200, 60, 20),
                          (4, 0.2, 100, 100, 40, 20)]))
  assert [(d[0], round(d[1], 2)) for d in dets] == [(2, 0.9), (0, 0.5)]
  assert dets[0][2:] == pytest.approx((260, 185, 340, 215))


def test_decode_empty():
  assert tld.decode(_out([])) == []


def test_pick_color_and_left_on_same_light():
  dets = tld.decode(_out([(2, 0.8, 300, 200, 80, 30), (1, 0.7, 310, 200, 70, 28)]))
  assert tld.pick(dets) == ("red", True, pytest.approx(0.8))


def test_pick_left_elsewhere_not_counted():
  dets = tld.decode(_out([(2, 0.8, 300, 200, 80, 30), (1, 0.7, 600, 400, 30, 20)]))
  assert tld.pick(dets)[:2] == ("red", False)


def test_pick_prefers_big_sure_light_and_ignores_signs():
  dets = tld.decode(_out([(0, 0.9, 100, 100, 10, 5), (2, 0.7, 300, 200, 80, 30), (3, 0.99, 320, 300, 90, 90)]))
  assert tld.pick(dets)[0] == "red"
  assert tld.pick(tld.decode(_out([(3, 0.99, 320, 300, 90, 90)]))) == ("", False, 0.0)


def test_vote_needs_three_of_five():
  v = tld.Vote()
  assert v.update("red", False) == ("", False)
  assert v.update("red", True) == ("", False)
  assert v.update("green", True) == ("", False)
  assert v.update("red", True) == ("red", True)
  for _ in range(3):
    shown = v.update("", False)
  assert shown == ("", False)


def test_crop_rgb_letterbox_and_colour():
  w, h, stride = 1920, 1080, 2048
  raw = np.zeros(stride * h * 3 // 2, dtype=np.uint8)
  raw[:stride * h] = 76                # Y of pure red
  uv = raw[stride * h:].reshape(h // 2, stride)
  uv[:, 0::2], uv[:, 1::2] = 85, 255   # U, V of pure red
  img = tld.crop_rgb(raw.tobytes(), w, h, stride, stride * h)
  assert img.shape == (1, 3, 640, 640) and img.dtype == np.float32
  assert img[0, :, 0, 0] == pytest.approx([114 / 255] * 3)   # grey band above (960x720 crop -> 640x480)
  assert img[0, 0, 320, 320] > 0.9 and img[0, 1, 320, 320] < 0.1 and img[0, 2, 320, 320] < 0.1


def test_write(tmp_path, monkeypatch):
  out = tmp_path / "s20tld.json"
  monkeypatch.setattr(tld, "OUT", str(out))
  tld.write({"color": "red", "left": True})
  d = json.loads(out.read_text())
  assert d["color"] == "red" and d["left"] is True and d["t"] > 0


def test_model_shipped():
  assert tld.MODEL.is_file() and tld.MODEL.stat().st_size > 10_000_000
