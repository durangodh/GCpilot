"""Pre-emptive overtake (s20/glb/auto_overtake.py): when it asks for a lane, and every input it fails closed on."""
from types import SimpleNamespace as NS
import unittest

from s20.glb import auto_overtake as ao
from s20.glb.tests import test_noo_lane_change_fsm as fsm

DT = 0.05


def nav(limit=100.0, **extra):
  state = {"speed_fresh": True, "off_route": False, "road_limit_kph": limit,
           "fresh": False, "kind": "none", "distance": -1.0, "tollgate": False, "next": None}
  state.update(extra)
  return state


def lead(d=50.0, kph=70.0, radar=True, present=True):
  return NS(present=present, radar=radar, dRel=d, vLead=kph / 3.6)


def lanes(current=2, count=3, left=True, right=True):
  return {"current": current, "count": count, "left_adjacent": left, "right_adjacent": right}


def car(kph=75.0, **extra):
  c = NS(vEgo=kph / 3.6, brakePressed=False, steeringPressed=False, steeringTorque=0.0,
         leftBlinker=False, rightBlinker=False, leftBlindspot=False, rightBlindspot=False)
  for k, v in extra.items():
    setattr(c, k, v)
  return c


class TestAutoOvertake(unittest.TestCase):
  def setUp(self):
    self.o = ao.AutoOvertake()
    self.o.speed_diff_kph = 20
    self.o.min_speed_kph = 60
    self.inputs = {"active": True, "car": car(), "v_cruise_kph": 100.0, "lead": lead(), "nav": nav(), "ego_lane": lanes(),
                       "left_open": True, "right_open": True}

  def step(self, n=1, **change):
    args = dict(self.inputs)
    args.update(change)
    out = None
    for _ in range(n):
      out = self.o.update(**args)
    return out

  def until_idle(self, limit, **change):
    for _ in range(limit):
      if self.step(**change) == 0 and self.o.state == ao.IDLE:
        return self.o.reason
    return None

  def trigger(self):
    self.assertEqual(self.step(29), 0)
    self.assertEqual(self.o.reason, "confirm_slow")
    self.assertEqual(self.step(), -1)
    self.assertEqual(self.o.state, ao.LEFT_WAIT)

  def change(self, **extra):
    """The lane change runs (starting, finishing) and ends."""
    self.step(10, starting=True, **extra)
    self.step(20, finishing=True, **extra)
    return self.step(**extra)

  def test_off_by_default(self):
    o = ao.AutoOvertake()
    self.assertEqual(o.update(True, car(), 100.0, lead(), nav(), lanes(), True, True), 0)
    self.assertEqual(o.reason, "off")

  def test_slow_lead_on_a_highway_asks_left_after_1_5_s(self):
    self.trigger()
    self.assertEqual(self.o.reason, "nudge")

  def test_fails_closed(self):
    cases = {
      "not_highway": {"nav": nav(limit=60.0)},
      "stale_speed_stream": {"nav": nav(speed_fresh=False)},
      "off_route": {"nav": nav(off_route=True)},
      "no_navi": {"nav": {}},
      "fork_ahead": {"nav": nav(fresh=True, kind="fork", distance=1500.0)},
      "tollgate_ahead": {"nav": nav(tollgate=True, distance=800.0)},
      "next_fork_ahead": {"nav": nav(distance=900.0, next={"fresh": True, "kind": "fork", "segment": 1000.0})},
      "vision_only_lead": {"lead": lead(radar=False)},
      "no_lead": {"lead": None},
      "lead_too_close": {"lead": lead(d=15.0)},
      "lead_too_far": {"lead": lead(d=120.0)},
      "lead_not_slow_enough": {"lead": lead(kph=85.0)},
      "jam": {"lead": lead(kph=25.0)},
      "below_min_speed": {"car": car(kph=55.0)},
      "no_set_speed": {"v_cruise_kph": 255.0},
      "set_speed_nan": {"v_cruise_kph": float("nan")},
      "driver_blinker": {"car": car(rightBlinker=True)},
      "brake": {"car": car(brakePressed=True)},
      "noo_or_remote": {"busy": True},
      "lane_change_running": {"starting": True},
      "no_camera_lanes": {"ego_lane": None},
      "no_left_line": {"ego_lane": lanes(left=False)},
      "leftmost_lane": {"ego_lane": lanes(current=1)},
      "left_road_edge": {"left_open": False},
      "left_blindspot": {"car": car(leftBlindspot=True)},
      "lateral_off": {"active": False},
    }
    for name, change in cases.items():
      with self.subTest(name):
        self.setUp()
        self.assertEqual(self.step(60, **change), 0)
        self.assertEqual(self.o.state, ao.IDLE)

  def test_next_maneuver_far_enough_is_fine(self):
    self.inputs["nav"] = nav(fresh=True, kind="turn", distance=2500.0,
                             next={"fresh": True, "kind": "fork", "segment": 1000.0})
    self.trigger()

  def test_slow_timer_restarts(self):
    self.step(20)
    self.step(lead=lead(kph=90.0))
    self.assertEqual(self.step(20), 0)
    self.assertEqual(self.step(10), -1)

  def test_waiting_tracks_the_side(self):
    self.trigger()
    self.assertTrue(self.o.can_move)
    for name, change in {"no_line": {"ego_lane": lanes(left=False)}, "no_camera": {"ego_lane": None},
                         "edge": {"left_open": False}, "bsd": {"car": car(leftBlindspot=True)}}.items():
      with self.subTest(name):
        self.assertEqual(self.step(**change), -1)
        self.assertFalse(self.o.can_move)
        self.assertEqual(self.step(), -1)
        self.assertTrue(self.o.can_move)

  def test_blindspot_waits_then_goes(self):
    self.step(40, car=car(leftBlindspot=True))
    self.assertEqual(self.o.reason, "blindspot")
    self.assertEqual(self.step(), -1)

  def test_driver_cancels_before_the_move(self):
    for name, c in {"brake": car(brakePressed=True), "right_torque": car(steeringPressed=True, steeringTorque=-1.0),
                    "right_blinker": car(rightBlinker=True)}.items():
      with self.subTest(name):
        self.setUp()
        self.trigger()
        self.assertEqual(self.step(car=c), 0)
        self.assertEqual(self.o.reason, "canceled")
        self.assertEqual(self.step(int(ao.CANCEL_COOLDOWN_S / DT) - 5), 0)
        self.assertEqual(self.o.reason, "cooldown")

  def test_left_nudge_and_own_blinker_do_not_cancel(self):
    self.trigger()
    self.assertEqual(self.step(car=car(steeringPressed=True, steeringTorque=1.0, leftBlinker=True)), -1)

  def test_brake_during_the_move_does_not_swing_back(self):
    self.trigger()
    self.step(starting=True)
    self.assertEqual(self.step(starting=True, car=car(brakePressed=True)), -1)
    self.assertEqual(self.step(starting=True, car=car(steeringPressed=True, steeringTorque=-1.0)), 0)
    self.assertEqual(self.o.reason, "canceled")

  def test_busy_mid_move_keeps_the_move(self):
    self.trigger()
    self.step(starting=True)
    self.assertEqual(self.step(starting=True, busy=True), -1)

  def test_lead_speeds_up_ends_the_request(self):
    self.trigger()
    self.assertEqual(self.step(10, lead=lead(kph=82.0)), -1)  # within the release margin
    self.assertEqual(self.step(25, lead=lead(kph=90.0)), 0)
    self.assertEqual(self.o.reason, "lead_fast")
    self.assertGreater(self.o.cooldown, 0.0)

  def test_short_lead_dropout_is_tolerated(self):
    self.trigger()
    self.assertEqual(self.step(10, lead=None), -1)
    self.assertEqual(self.step(5), -1)

  def test_route_maneuver_appearing_ends_the_request(self):
    self.trigger()
    self.assertEqual(self.step(nav=nav(fresh=True, kind="fork", distance=1900.0)), 0)
    self.assertEqual(self.o.reason, "maneuver")

  def test_request_that_never_moves_times_out(self):
    self.trigger()
    self.assertEqual(self.until_idle(int(ao.START_TIMEOUT_S / DT) + 5), "timeout")

  def test_aborted_move_cools_down(self):
    self.trigger()
    self.step(5, starting=True)
    self.assertEqual(self.step(), 0)
    self.assertEqual(self.o.reason, "aborted")
    self.assertGreaterEqual(self.o.cooldown, ao.CANCEL_COOLDOWN_S - 1)

  def test_without_return_it_is_done(self):
    self.o.return_right = False
    self.trigger()
    self.assertEqual(self.change(), 0)
    self.assertEqual((self.o.state, self.o.reason), (ao.IDLE, "done"))
    self.assertEqual(self.step(int(ao.COOLDOWN_S / DT) - 40), 0)
    self.assertEqual(self.o.reason, "cooldown")

  def test_back_to_the_right_once_passed(self):
    self.trigger()
    self.assertEqual(self.change(car=car(kph=75.0)), 0)
    self.assertEqual(self.o.state, ao.PASSING)
    # 100 vs 70 km/h: gap 50 m + 20 m + 1 s at 100 km/h = 97.8 m, gained at 8.3 m/s
    fast = car(kph=100.0)
    self.assertEqual(self.step(200, car=fast, lead=None), 0)
    self.assertEqual(self.o.reason, "passing")
    self.step(40, car=fast, lead=None)
    self.assertEqual(self.o.reason, "confirm_right")
    self.assertEqual(self.step(20, car=fast, lead=None), 1)
    self.assertEqual(self.o.state, ao.RIGHT_WAIT)
    # left torque cancels the way back, right torque (the nudge) does not
    self.assertEqual(self.step(car=car(kph=100.0, steeringPressed=True, steeringTorque=-1.0)), 1)
    self.assertEqual(self.change(car=fast), 0)
    self.assertEqual((self.o.state, self.o.reason), (ao.IDLE, "done"))

  def test_right_side_must_be_clear(self):
    fast = car(kph=100.0)
    for name, change in {"bsd": {"car": car(kph=100.0, rightBlindspot=True)}, "edge": {"right_open": False},
                         "no_line": {"ego_lane": lanes(right=False)}, "rightmost": {"ego_lane": lanes(current=3)},
                         "no_camera": {"ego_lane": None}}.items():
      with self.subTest(name):
        self.setUp()
        self.trigger()
        self.change()
        self.step(240, car=fast)
        self.assertEqual(self.step(60, **change), 0)
        self.assertEqual(self.o.state, ao.PASSING)
        self.assertEqual(self.step(20, car=fast), 1)

  def test_not_passed_yet_when_held_back(self):
    self.trigger()
    self.change()
    self.assertEqual(self.step(400, car=car(kph=72.0)), 0)
    self.assertEqual(self.o.reason, "passing")

  def test_passing_gives_up(self):
    self.trigger()
    self.change()
    self.assertEqual(self.until_idle(int(ao.PASSING_MAX_S / DT) + 5, car=car(kph=70.0)), "return_timeout")

  def test_driver_lane_change_ends_passing(self):
    self.trigger()
    self.change()
    self.assertEqual(self.step(starting=True), 0)
    self.assertEqual((self.o.state, self.o.reason), (ao.IDLE, "busy"))

  def test_turning_off_resets(self):
    self.trigger()
    self.o.speed_diff_kph = 0
    self.assertEqual(self.step(), 0)
    self.assertEqual((self.o.state, self.o.cooldown), (ao.IDLE, 0.0))


class TestOvertakeFsm(unittest.TestCase):
  """The overtake request through DesireHelper's lane change FSM (start mode, BSD, yielding to NOO)."""
  def setUp(self):
    fsm.TestNooLaneChangeFsm.setUp(self)
    self.helper.noo_enabled = False
    self.helper.overtake.speed_diff_kph = 20
    self.helper.navigation_route.update = lambda: nav()
    self.radar = NS(leadOne=lead())

  def run_frames(self, n, c):
    for _ in range(n):
      self.helper.update(c, True, 0.0, None, self.radar)

  def cruising(self, **extra):
    c = fsm.car(75)
    c.vCruise = 100.0
    for k, v in extra.items():
      setattr(c, k, v)
    return c

  def test_nudge_starts_it(self):
    self.run_frames(31, self.cruising())
    self.assertEqual(self.helper.noo_direction, -1)   # published: the ESP32 blinker follows it
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)
    self.run_frames(80, self.cruising())
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)
    self.run_frames(1, self.cruising(steeringPressed=True, steeringTorque=1.0))
    self.assertEqual(self.helper.lane_change_state, fsm.STARTING)

  def test_by_itself_after_the_signal(self):
    self.helper.overtake.nudge = False
    self.run_frames(31, self.cruising())
    self.run_frames(int(ao.SIGNAL_S / DT) - 2, self.cruising())
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)
    self.run_frames(4, self.cruising())
    self.assertEqual(self.helper.lane_change_state, fsm.STARTING)

  def test_need_torque_setting_keeps_the_nudge(self):
    self.helper.overtake.nudge = False
    self.helper.lane_change_need_torque = 1
    self.run_frames(31 + 80, self.cruising())
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)

  def test_blindspot_holds_the_start(self):
    self.helper.overtake.nudge = False
    self.run_frames(31, self.cruising())
    self.run_frames(80, self.cruising(leftBlindspot=True))
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)
    self.run_frames(1, self.cruising())
    self.assertEqual(self.helper.lane_change_state, fsm.STARTING)

  def test_noo_request_wins(self):
    self.helper.noo_enabled = True
    self.helper.noo_controller.direction = 1
    self.run_frames(60, self.cruising())
    self.assertEqual(self.helper.overtake.state, ao.IDLE)
    self.assertEqual(self.helper.noo_direction, 1)

  def test_lost_lane_holds_the_start(self):
    self.run_frames(31, self.cruising())
    lost = self.helper.navigation_route.camera_lane_estimate
    self.helper.navigation_route.camera_lane_estimate = lambda model: (None, "test")
    self.run_frames(40, self.cruising(steeringPressed=True, steeringTorque=1.0))
    self.assertEqual(self.helper.lane_change_state, fsm.PRE)
    self.assertEqual(self.helper.overtake.reason, "no_lane")
    self.helper.navigation_route.camera_lane_estimate = lost
    self.run_frames(2, self.cruising(steeringPressed=True, steeringTorque=1.0))
    self.assertEqual(self.helper.lane_change_state, fsm.STARTING)

  def test_needs_lane_change_assist(self):
    self.helper.lane_change_enabled = False
    self.run_frames(60, self.cruising())
    self.assertEqual(self.helper.overtake.reason, "standby")
    self.assertEqual(self.helper.lane_change_state, fsm.OFF)

  def test_no_radar_message_no_overtake(self):
    self.radar = None
    self.run_frames(60, self.cruising())
    self.assertEqual(self.helper.overtake.reason, "no_lead")


if __name__ == "__main__":
  unittest.main()
