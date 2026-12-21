import numpy as np
import pytest

from openpilot.selfdrive.navigation.odin import encode_nav_instruction


# from the reference's test_k_navigation
@pytest.mark.parametrize('distance', [float('nan'), float('inf'), -float('inf')])
def test_invalid_distance_clears_command(distance):
  assert not encode_nav_instruction('turn', 'right', distance, distance_mode='log1p', include_destination=True).any()


@pytest.mark.parametrize('kind,side,code', [('turn', 'right', 10), ('merge', 'left', 38), ('arrive', 'right', 5),
                                            ('off ramp', 'straight', 17), ('invalid', '', None)])
def test_k_navigation_vector(kind, side, code):
  vector = encode_nav_instruction(kind, side, 100, distance_mode='log1p', include_destination=True)
  assert vector.shape == (1, 47) and vector.dtype == np.float32
  if code is not None:
    assert vector[0, code] == 1 and vector[0, -1] == pytest.approx(np.log1p(1.))
  else:
    assert not vector.any()


def test_the_atc_guide_goes_out_as_the_reference_nav_instruction():
  from cereal import messaging
  from s20.navi.atc import AutoTurn

  atc = AutoTurn(route=object(), params=object())
  atc._update_guide({'guidance_fresh': True, 'turn_type': 13, 'distance': 250.0,
                     'next': {'turn_type': 12, 'segment': 300.0}}, 0.0, 1.0)
  msg = messaging.new_message('navInstruction')
  atc.fill_nav_instruction(msg)
  ni = msg.navInstruction
  assert msg.valid and (ni.maneuverType, ni.maneuverModifier, ni.maneuverDistance) == ('turn', 'right', 250.0)
  assert [(m.type, m.modifier) for m in ni.allManeuvers] == [('turn', 'right'), ('turn', 'left')]
  vector = encode_nav_instruction(ni.maneuverType, ni.maneuverModifier, ni.maneuverDistance,
                                  distance_mode='log1p', include_destination=True)
  assert vector[0, 10] == 1 and vector[0, -1] == pytest.approx(np.log1p(2.5))

  atc._update_guide({'guidance_fresh': False}, 0.0, 2.0)
  msg = messaging.new_message('navInstruction')
  atc.fill_nav_instruction(msg)
  assert not msg.valid
