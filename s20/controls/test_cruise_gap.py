from cereal import log

from s20.controls.cruise_gap import AutoGap, lead_t_follow, cruise_gap, gap_accel_boost, gap_jerk_factor, gap_personality, gap_t_follow, GAP_NAMES
from openpilot.selfdrive.controls.lib.accel_boost import get_accel_boost
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_jerk_factor

P = log.LongitudinalPersonality


def test_gaps():
  assert [gap_t_follow(g) for g in (1, 2, 3, 4)] == [1.0, 1.2, 1.5, 1.8]
  assert [gap_jerk_factor(g) for g in (1, 2, 3, 4)] == [0.4, 0.65, 0.9, 1.0]
  assert [gap_personality(g) for g in (1, 2, 3, 4)] == [P.aggressive, P.standard, P.standard, P.relaxed]


def test_four_personality_steps():
  # accel boost: 1 aggressive, 3 standard, 4 relaxed exactly; 2 halfway between aggressive and standard. Jerk factor:
  # 0.1 under upstream's for all but relaxed (on request)
  # the boost's fraction 0.1 over upstream's for all but relaxed (on request)
  def more(b):
    return (b[0], round(b[1] + 0.1, 3))
  assert gap_accel_boost(1) == more(get_accel_boost(P.aggressive)) and gap_jerk_factor(1) == round(get_jerk_factor(P.aggressive) - 0.1, 3)
  assert gap_accel_boost(3) == more(get_accel_boost(P.standard)) and gap_jerk_factor(3) == round(get_jerk_factor(P.standard) - 0.1, 3)
  assert gap_accel_boost(4) == get_accel_boost(P.relaxed) and gap_jerk_factor(4) == get_jerk_factor(P.relaxed)
  mid = [(a + s) / 2 for a, s in zip(get_accel_boost(P.aggressive), get_accel_boost(P.standard), strict=True)]
  assert gap_accel_boost(2) == more(tuple(round(m, 3) for m in mid))
  assert gap_jerk_factor(2) == round((get_jerk_factor(P.aggressive) + get_jerk_factor(P.standard)) / 2 - 0.1, 3)
  assert GAP_NAMES == ("민첩", "경쾌", "표준", "편안")


def test_no_gap_is_standard():
  assert cruise_gap(0) == 3 and cruise_gap(None) == 3 and cruise_gap(-1) == 3 and cruise_gap(7) == 4


def run(g, kph, seconds=0.05, room=float('inf')):
  for _ in range(max(1, int(round(seconds / 0.05)))):
    g.update(kph, 0.05, room)
  return g.step


def test_auto_gap_steps_by_speed():
  for kph, step in ((0, 1), (30, 1), (31, 2), (60, 2), (61, 3), (110, 3), (111, 4), (150, 4)):
    assert run(AutoGap(), kph) == step, kph


def test_auto_gap_goes_down_3_kph_lower():
  g = AutoGap()
  assert run(g, 31) == 2
  assert run(g, 29) == 2 and run(g, 27.6) == 2
  assert run(g, 27.4) == 1
  g = AutoGap()
  assert run(g, 112) == 4 and run(g, 108) == 4 and run(g, 107) == 3


def test_auto_gap_shorter_quickly_longer_slowly():
  g = AutoGap()
  run(g, 40)
  assert g.t_follow == 1.2
  run(g, 70, 1.0)  # longer: 0.1 s a second
  assert 1.29 < g.t_follow < 1.31
  run(g, 70, 3.0)
  assert g.t_follow == 1.5
  run(g, 40, 0.5)  # shorter: 0.3 s a second
  assert 1.34 < g.t_follow < 1.36
  run(g, 40, 2.0)
  assert g.t_follow == 1.2


def test_auto_gap_longer_only_as_far_as_the_lead_is():
  g = AutoGap()
  run(g, 40)
  run(g, 70, 1.0, room=1.25)  # the lead is only 1.25 s away: no further
  assert g.t_follow == 1.25
  run(g, 70, 1.0, room=1.1)  # closer still: it stays, it does not shrink for the lead
  assert g.t_follow == 1.25
  run(g, 70, 10.0, room=2.0)
  assert g.t_follow == 1.5


def test_lead_t_follow():
  # the MPC's desired distance: v^2 / 2b + t v + stop - v_lead^2 / 2b
  v, t, stop, brake = 20.0, 1.5, 5.0, 2.7
  d = t * v + stop
  assert abs(lead_t_follow(d, v, v, stop, brake) - t) < 1e-9
  assert lead_t_follow(10.0, 0.5, 0.0, stop, brake) == float('inf')


class FakeParams:
  def __init__(self, values):
    self.values = values

  def get(self, key, return_default=False):
    return self.values.get(key)


def test_auto_gap_times_from_params():
  g = AutoGap()
  g.read_params(FakeParams({"AutoGapTime1": 90, "AutoGapTime2": 130, "AutoGapTime3": 500, "AutoGapTime4": None}))
  assert g.times == [0.9, 1.3, 3.0, 1.8]  # 5.0 s kept at 3.0, none the default
  run(g, 40)
  assert g.t_follow == 1.3


def test_gap_auto_off_the_button_sets_the_step():
  from s20.controls.cruise_gap import personality_step
  g = AutoGap()
  for _ in range(100):
    g.update(120, 0.05, step=2)  # off: the button's step 2 at any speed
  assert g.step == 2 and g.t_follow == 1.2
  run(g, 120)  # back on: by the speed again
  assert g.step == 4
  assert personality_step(True, 1, 4) == 1   # on: the button's
  assert personality_step(False, 1, 4) == 4  # off: the Options panel's
  assert personality_step(False, 1, None) == 3  # unset: standard
