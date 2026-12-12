import unittest
from types import SimpleNamespace

from s20.controls.cruise_resume import CruiseResume

DEFAULTS = {"AutoResumeFromGas": 1, "AutoResumeFromGasSpeedMode": 0, "AutoGasTokSpeed": 30, "AutoGasResumeGuard": 1,
            "AutoGasTapSpeedIncrement": 5,
            "AutoResumeFromBrakeRelease": 0, "AutoResumeFromBrakeCarSpeed": 30, "AutoResumeFromBrakeReleaseDist": 10,
            "AutoCruiseOnLead": 0, "CruiseOnDist": 400}


def cs(kph=60., brake=False, gas=False, angle=0., blinker=False):
  return SimpleNamespace(vEgo=kph / 3.6, vEgoCluster=kph / 3.6, brakePressed=brake, gasPressed=gas,
                         steeringAngleDeg=angle, leftBlinker=blinker, rightBlinker=False)


class TestCruiseResume(unittest.TestCase):
  def make(self, **cfg):
    r = CruiseResume(dict(DEFAULTS, **cfg))
    r.arm()
    return r

  def brake(self, r, t=0., kph=60.):
    """cruise on at 80, brake pressed then released"""
    self.assertIsNone(r.update(cs(kph, brake=True), True, 80., t))
    return r.update(cs(kph), False, 80., t + 0.5)

  def test_gas_resumes_at_current_speed(self):
    r = self.make()
    self.assertIsNone(self.brake(r))
    self.assertEqual(r.update(cs(55, gas=True), False, 80., 2.), 55.)

  def test_gas_speed_mode_1_takes_set_speed(self):
    r = self.make(AutoResumeFromGasSpeedMode=1)
    self.brake(r)
    self.assertEqual(r.update(cs(55, gas=True), False, 80., 2.), 80.)

  def test_gas_blocked_below_speed_wheel_blinker_close_lead_unarmed(self):
    r = self.make()
    self.brake(r)
    self.assertIsNone(r.update(cs(25, gas=True), False, 80., 2.))
    self.assertIsNone(r.update(cs(55, gas=True, angle=25.), False, 80., 2.1))
    self.assertIsNone(r.update(cs(55, gas=True, blinker=True), False, 80., 2.2))
    r.set_lead(8.)  # closer than max(5, 0.8 s) at 55 km/h
    self.assertIsNone(r.update(cs(55, gas=True), False, 80., 2.3))
    r2 = CruiseResume(dict(DEFAULTS))  # never started by SET / RES
    self.assertIsNone(r2.update(cs(55, gas=True), False, 80., 0.))

  def test_gas_off(self):
    r = self.make(AutoResumeFromGas=0)
    self.brake(r)
    self.assertIsNone(r.update(cs(55, gas=True), False, 80., 2.))

  def test_gas_tap_raises_set_speed(self):
    r = self.make()
    self.assertIsNone(r.update(cs(60, gas=True), True, 80., 0.))
    self.assertEqual(r.update(cs(62), True, 82.4, 0.3), 85.)  # the set speed at the press + 5
    self.assertIsNone(r.update(cs(62), True, 85., 0.4))

  def test_gas_tap_needs_quick_tap_cruise_on_moving(self):
    r = self.make()
    r.update(cs(60, gas=True), True, 80., 0.)
    self.assertIsNone(r.update(cs(70), True, 80., 0.8))  # held: no tap
    r.update(cs(60, gas=True), False, 80., 1.)
    self.assertIsNone(r.update(cs(60), False, 80., 1.2))  # cruise off at the press
    r.update(cs(0, gas=True), True, 30., 2.)
    self.assertIsNone(r.update(cs(3), True, 30., 2.3))  # pulled away from a stop
    r.update(cs(60, gas=True), True, 80., 3.)
    self.assertIsNone(r.update(cs(60), False, 80., 3.3))  # cruise off by the release
    r.update(cs(60, gas=True), True, 143., 4.)
    self.assertEqual(r.update(cs(60), True, 143., 4.3), 145.)  # clipped
    off = self.make(AutoGasTapSpeedIncrement=0)
    off.update(cs(60, gas=True), True, 80., 0.)
    self.assertIsNone(off.update(cs(60), True, 80., 0.3))

  def test_tap_resume_only_with_2(self):
    r = self.make(AutoResumeFromGas=2, AutoGasResumeGuard=0)
    r.update(cs(55), False, 80., 0.)
    r.cfg["AutoGasTokSpeed"] = 60  # held: below the speed, no resume while pressed
    self.assertIsNone(r.update(cs(55, gas=True), False, 80., 1.))
    r.cfg["AutoGasTokSpeed"] = 30
    self.assertEqual(r.update(cs(55), False, 80., 1.3), 55.)

  def test_brake_then_gas_with_lead(self):
    r = self.make(AutoResumeFromGas=1)
    r.cfg["AutoGasTokSpeed"] = 60  # no gas resume while held at 40
    self.brake(r, 0., 40.)
    r.set_lead(30.)
    self.assertIsNone(r.update(cs(40, gas=True), False, 80., 3.))
    self.assertEqual(r.update(cs(40), False, 80., 4.), 80.)

  def test_brake_then_gas_needs_lead_and_time(self):
    r = self.make()
    r.cfg["AutoGasTokSpeed"] = 60
    self.brake(r, 0., 40.)
    r.update(cs(40, gas=True), False, 80., 3.)
    self.assertIsNone(r.update(cs(40), False, 80., 4.))  # no lead
    r.set_lead(30.)  # cruise was off at this brake: nothing pending
    self.assertIsNone(r.update(cs(40, brake=True), False, 80., 10.))
    r.update(cs(40), False, 80., 10.5)
    r.update(cs(40, gas=True), False, 80., 11.)
    self.assertIsNone(r.update(cs(40), False, 80., 12.))
    r2 = self.make()
    r2.cfg["AutoGasTokSpeed"] = 60
    r2.set_lead(30.)
    self.brake(r2, 0., 40.)
    r2.update(cs(40, gas=True), False, 80., 16.)
    self.assertIsNone(r2.update(cs(40), False, 80., 16.5))  # after 15 s

  def test_brake_release(self):
    r = self.make(AutoResumeFromBrakeRelease=1)
    self.assertEqual(self.brake(r, 0., 50.), 50.)  # no lead
    r.set_lead(8.)
    self.assertIsNone(self.brake(r, 1., 50.))  # lead within 10 m
    r.set_lead(20.)
    self.assertEqual(self.brake(r, 2., 50.), 50.)
    self.assertIsNone(self.brake(r, 3., 20.))  # under 30 km/h

  def test_brake_release_off_by_default(self):
    r = self.make()
    self.assertIsNone(self.brake(r, 0., 50.))

  def test_disarm(self):
    r = self.make(AutoResumeFromBrakeRelease=1)
    r.disarm()
    self.assertIsNone(self.brake(r, 0., 50.))
    self.assertIsNone(r.update(cs(55, gas=True), False, 80., 2.))

class TestLeadCruiseOn(unittest.TestCase):
  """carrot cruise.py 'Cruise on (fcw)': cruise off, both pedals released, closing on a radar lead"""
  def make(self, **cfg):
    r = CruiseResume(dict(DEFAULTS, **{"AutoCruiseOnLead": 1, **cfg}))
    r.arm()
    return r

  def test_unsafe_stop_turns_cruise_on(self):
    r = self.make()
    # 60 km/h toward a stopped car 40 m ahead: 40 - 16.7^2/3 - 16.7^2/3 = -145 m < 4 m
    r.set_lead(40., 0.)
    self.assertEqual(r.update(cs(60), False, 80., 1.), 80.)  # max(set 80, 60)
    self.assertAlmostEqual(r.update(cs(60), False, 50., 2.), 60.)  # max(set 50, 60)

  def test_safe_gap_stays_off(self):
    r = self.make()
    # 60 km/h behind a 60 km/h lead 100 m ahead: 100 - 92.6 - 0 = 7.4 m >= 4 m
    r.set_lead(100., 60.)
    self.assertIsNone(r.update(cs(60), False, 80., 1.))
    # 97 m: 4.4 m left, still off; 96 m: 3.4 m, on
    r.set_lead(97., 60.)
    self.assertIsNone(r.update(cs(60), False, 80., 2.))
    r.set_lead(96., 60.)
    self.assertEqual(r.update(cs(60), False, 80., 3.), 80.)

  def test_cruise_on_dist(self):
    r = self.make(CruiseOnDist=1000)  # 10 m
    # 1 km/h behind a 10 km/h lead: d_final = d - 0.03 - 0.6, safe at 8 m
    r.set_lead(9., 10.)
    self.assertEqual(r.update(cs(1), False, 30., 1.), 30.)
    r.set_lead(11., 10.)
    self.assertIsNone(r.update(cs(1), False, 30., 2.))
    r = self.make(CruiseOnDist=0)
    r.set_lead(9., 10.)
    self.assertIsNone(r.update(cs(1), False, 30., 1.))

  def test_blocked(self):
    r = self.make(AutoCruiseOnLead=0)
    r.set_lead(40., 0.)
    self.assertIsNone(r.update(cs(60), False, 80., 1.))  # off by default
    r = CruiseResume(dict(DEFAULTS, AutoCruiseOnLead=1))
    r.set_lead(40., 0.)
    self.assertIsNone(r.update(cs(60), False, 80., 1.))  # no SET / RES in this drive
    r = self.make(AutoResumeFromGas=0)  # the gas resume would bring it back by itself
    r.set_lead(40., 0.)
    self.assertIsNone(r.update(cs(60), True, 80., 1.))  # already on
    self.assertIsNone(r.update(cs(60, angle=75.), False, 80., 2.))  # wheel over 70
    self.assertIsNone(r.update(cs(0), False, 80., 3.))  # stopped
    self.assertIsNone(r.update(cs(60, gas=True), False, 80., 4.))  # gas
    self.assertIsNone(r.update(cs(60), False, 80., 4.1))  # gas just released (that frame)
    self.assertIsNone(r.update(cs(60, brake=True), False, 80., 5.))  # brake
    self.assertIsNone(r.update(cs(60), False, 80., 5.1))  # brake just released (that frame)
    self.assertEqual(r.update(cs(60), False, 80., 5.2), 80.)
    r.set_lead(None)
    self.assertIsNone(r.update(cs(60), False, 80., 6.))  # no lead
    r.disarm()
    r.set_lead(40., 0.)
    self.assertIsNone(r.update(cs(60), False, 80., 7.))  # CANCEL


if __name__ == "__main__":
  unittest.main()
