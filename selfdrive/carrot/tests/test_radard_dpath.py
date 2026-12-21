import pytest
import math
from types import SimpleNamespace

from openpilot.selfdrive.carrot.radar import (
  effective_radar_track_mode,
)
from openpilot.selfdrive.carrot.radar_motion.coordinates import device_yaw_to_radar
from openpilot.selfdrive.carrot.radar_motion.predictor import project_to_model_path, radar_target_velocity_in_ego_frame
from openpilot.selfdrive.carrot.radar_motion.controller import _model_path
from openpilot.selfdrive.carrot.radar_motion.timing import front_radar_distance_delay_s, VOLKSWAGEN_MEB_FLAG


@pytest.mark.parametrize("value", (math.nan, math.inf, -math.inf))
def test_invalid_device_yaw_is_not_used(value):
  assert device_yaw_to_radar(value) == 0.0


@pytest.mark.parametrize("side", (-1.0, 1.0))
def test_model_path_is_converted_once_inside_projection(side):
  model = SimpleNamespace(position=SimpleNamespace(x=(0.0, 20.0), y=(0.0, -side * 2.0)))
  path = _model_path(model)
  assert path[-1][1] == -side * 2.0
  assert project_to_model_path(path, 20.0, side * 2.0).d_path == pytest.approx(0.0)


@pytest.mark.parametrize("configured_mode", (-2, -1, 0, 1, 2, 3))
def test_hyundai_keeps_configured_radar_track_mode(configured_mode: int) -> None:
  assert effective_radar_track_mode(
    "hyundai", False, configured_mode,
  ) == configured_mode


@pytest.mark.parametrize(
  "brand", ("volkswagen", "honda", "toyota", "ford", "subaru"),
)
@pytest.mark.parametrize("configured_mode", (-2, -1, 0, 1, 2, 3))
def test_other_brands_ignore_option_and_use_front_radar(
  brand: str,
  configured_mode: int,
) -> None:
  assert effective_radar_track_mode(
    brand, False, configured_mode,
  ) == 1


@pytest.mark.parametrize("configured_mode", (-2, -1, 0, 1, 2, 3))
def test_other_brands_without_radar_use_vision(configured_mode: int) -> None:
  assert effective_radar_track_mode(
    "mazda", True, configured_mode,
  ) == -2


@pytest.mark.parametrize("flags", (VOLKSWAGEN_MEB_FLAG, VOLKSWAGEN_MEB_FLAG | 128, 16496))
def test_meb_distance_delay_does_not_change_ego_history(flags):
  from cereal import car

  cp = car.CarParams.new_message(brand="volkswagen", flags=int(flags), radarDelay=0.8)
  assert front_radar_distance_delay_s(cp) == 0.0
  assert cp.radarDelay == pytest.approx(0.8)


@pytest.mark.parametrize("brand,flags", (("volkswagen", 0), ("hyundai", VOLKSWAGEN_MEB_FLAG), ("toyota", 0)))
def test_other_platforms_keep_distance_delay(brand, flags):
  cp = SimpleNamespace(brand=brand, flags=flags, radarDelay=0.1)
  assert front_radar_distance_delay_s(cp) == 0.1


@pytest.mark.parametrize("flags,scc_bus,expected", ((0, 2, 0), (0, 0, 1)))
def test_hyundai_radar_track_mode_follows_radar_interface(flags, scc_bus, expected):
  from openpilot.selfdrive.carrot.radar.radard_dpath import configured_radar_track_mode
  cp = SimpleNamespace(brand="hyundai", flags=flags, sccBus=scc_bus, openpilotLongitudinalControl=True)
  assert configured_radar_track_mode(cp) == expected
