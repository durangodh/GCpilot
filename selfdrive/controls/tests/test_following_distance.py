import pytest
import itertools
from parameterized import parameterized_class

from cereal import log

from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import desired_follow_distance
from openpilot.selfdrive.controls.ntune import ntune_comfort_brake, ntune_stop_distance
from openpilot.selfdrive.carrot.t_follow import get_speed_t_follow_factor
from openpilot.common.params import Params
from openpilot.selfdrive.test.longitudinal_maneuvers.maneuver import Maneuver


# the planner's following time (selfdrive/carrot/carrot_functions.py CarrotPlanner.get_T_FOLLOW) at a steady speed:
# the gap setting of the personality (TFollowGap1-3, the reference's 1.1 / 1.2 / 1.4 s), scaled by SpeedTFFactor,
# not comma's fixed 1.25 / 1.45 / 1.75 s; the MPC's distance with the nTune brake strength and stop distance
GAP_KEYS = {log.LongitudinalPersonality.aggressive: "TFollowGap1", log.LongitudinalPersonality.standard: "TFollowGap2",
            log.LongitudinalPersonality.relaxed: "TFollowGap3", log.LongitudinalPersonality.moreRelaxed: "TFollowGap4"}


def planner_t_follow(personality, v_ego):
  params = Params()
  value = lambda k: float(params.get(k) if params.get(k) is not None else params.get_default_value(k))  # noqa: E731
  return value(GAP_KEYS[personality]) / 100. * get_speed_t_follow_factor(int(value("SpeedTFFactor")), v_ego * 3.6)


def run_following_distance_simulation(v_lead, t_end=100.0, e2e=False, personality=0):
  man = Maneuver(
    '',
    duration=t_end,
    initial_speed=float(v_lead),
    lead_relevancy=True,
    initial_distance_lead=100,
    speed_lead_values=[v_lead],
    breakpoints=[0.],
    e2e=e2e,
    personality=personality,
  )
  valid, output = man.evaluate()
  assert valid
  return output[-1,2] - output[-1,1]


@parameterized_class(("e2e", "personality", "speed"), itertools.product(
                      [True, False], # e2e
                      [log.LongitudinalPersonality.relaxed, # personality
                       log.LongitudinalPersonality.standard,
                       log.LongitudinalPersonality.aggressive],
                      [0,10,35])) # speed
class TestFollowingDistance:
  def test_following_distance(self):
    v_lead = float(self.speed)
    simulation_steady_state = run_following_distance_simulation(v_lead, e2e=self.e2e, personality=self.personality)
    correct_steady_state = desired_follow_distance(v_lead, v_lead, ntune_comfort_brake(), ntune_stop_distance(),
                                                   planner_t_follow(self.personality, v_lead))
    err_ratio = 0.2 if self.e2e else 0.1
    abs_err_margin = 0.5 if v_lead > 0.0 else 1.15
    assert simulation_steady_state == pytest.approx(correct_steady_state, abs=err_ratio * correct_steady_state + abs_err_margin)
