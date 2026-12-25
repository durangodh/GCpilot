import json

import numpy as np
import pytest

from openpilot.common.transformations.camera import _npilot_config, is_npilot_fe


@pytest.mark.parametrize("names, expected", [
  (["SONY_IMX555", "SLSI_S5K3L6", "HYNIX_HI847"], True),
  (["SONY_IMX555", "SLSI_S5K2LA", "SLSI_S5KGW2"], False),
  ([], False),
])
def test_fe_by_sensor(tmp_path, names, expected):
  for i, name in enumerate(names):
    (tmp_path / f"rear{i}_camtype").write_text(name + "\n")
  assert is_npilot_fe(str(tmp_path / "*camtype")) is expected


def test_unreadable_sensor_file(tmp_path):
  (tmp_path / "rear_camtype").mkdir()
  (tmp_path / "rear2_camtype").write_bytes(b"\xff\xfe")
  assert not is_npilot_fe(str(tmp_path / "*camtype"))


@pytest.mark.parametrize("fe, expected", [(True, 1428.57), (False, 1904.76)])
@pytest.mark.parametrize("data", [None, {"road_focal_length": 3000 * 1920 / 4032 * 4 / 3}, "own"])
def test_road_focal_length(tmp_path, fe, expected, data):
  """No file, one from before the FE had its own scale, and one with the scale."""
  path = tmp_path / "camera.json"
  if data == "own":
    data = {"road_focal_length": expected, "road_focal_scale": 1. if fe else 4 / 3}
  if data:
    path.write_text(json.dumps(data))
  assert _npilot_config(str(path), fe).fcam.focal_length == pytest.approx(expected, abs=.01)


def test_fe_shows_the_model_what_the_s20_does():
  """A direction seen through each phone's own ultra-wide must land on the same ray of its config."""
  s20, fe = (769.3, 961.3, 722.3), (754.4, 956.7, 736.0)
  for x in np.linspace(-0.55, 0.55, 9):
    for y in np.linspace(-0.25, 0.35, 5):
      rays = []
      for (f, cx, cy), is_fe in ((s20, False), (fe, True)):
        rays.append(np.linalg.inv(_npilot_config(fe=is_fe).ecam.intrinsics) @ [cx + f * x, cy + f * y, 1.0])
      np.testing.assert_allclose(rays[0], rays[1], atol=3e-4)
