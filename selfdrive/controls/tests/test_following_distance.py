import pytest
import itertools
from parameterized import parameterized_class

from openpilot.selfdrive.carrot.carrot_functions import CarrotPlanner
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_safe_obstacle_distance, get_stopped_equivalence_factor
from openpilot.selfdrive.test.longitudinal_maneuvers.maneuver import Maneuver
from s20.controls.cruise_gap import gap_personality


def desired_follow_distance(v_ego, v_lead, t_follow, comfort_brake, stop_distance):
  return get_safe_obstacle_distance(v_ego, t_follow, comfort_brake, stop_distance) - get_stopped_equivalence_factor(v_lead)


def carrot_t_follow(lead_distance_bars, v_ego):
  """the following time of the gap at a steady speed: TFollowGap1..4 with the speed's scale"""
  carrot = CarrotPlanner()
  for _ in range(40):  # the reference planner reads its params on its 10th..40th update
    carrot._params_update()
  tf = carrot._get_base_t_follow(gap_personality(lead_distance_bars), v_ego)
  return carrot._apply_speed_t_follow_scale(tf, v_ego), carrot.comfort_brake, carrot.stop_distance


def run_following_distance_simulation(v_lead, t_end=100.0, lead_distance_bars=0):
  man = Maneuver(
    '',
    duration=t_end,
    initial_speed=float(v_lead),
    lead_relevancy=True,
    initial_distance_lead=100,
    speed_lead_values=[v_lead],
    breakpoints=[0.],
    lead_distance_bars=lead_distance_bars,
  )
  valid, output = man.evaluate()
  assert valid
  return output[-1,2] - output[-1,1]


@parameterized_class(("lead_distance_bars", "speed"), itertools.product(
                      [1, 2, 3, 4], # distance bars
                      [0,10,35])) # speed
class TestFollowingDistance:
  def test_following_distance(self):
    v_lead = float(self.speed)
    simulation_steady_state = run_following_distance_simulation(v_lead, lead_distance_bars=self.lead_distance_bars)
    # GC pilot: the distance bars are the personality, its following time TFollowGap1..4 (s20/controls/cruise_gap.py)
    tf, comfort_brake, stop_distance = carrot_t_follow(self.lead_distance_bars, v_lead)
    correct_steady_state = desired_follow_distance(v_lead, v_lead, tf, comfort_brake, stop_distance)
    abs_err_margin = 0.5 if v_lead > 0.0 else 1.15
    assert simulation_steady_state == pytest.approx(correct_steady_state, abs=0.1 * correct_steady_state + abs_err_margin)
