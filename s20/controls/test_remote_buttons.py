# GC pilot: the Bluetooth remote's cruise buttons (g_blinker RemoteButtonSource) through CruiseStateManager, the
# speed camera wheel vibration from the navi ctrl file and the remote's voice request in the HUD packet
import json
import os
import tempfile
import time
import unittest
from collections import deque
from unittest import mock

from cereal import car
from openpilot.common.params import Params
from opendbc.car.hyundai.carstate import BUTTONS_DICT
from openpilot.selfdrive.controls.neokii import cruise_state_manager as csm_mod
from openpilot.selfdrive.controls.neokii.cruise_state_manager import CruiseStateManager
from openpilot.selfdrive.controls.neokii import navi_controller
from s20.glb.hud_remote import RemoteButtonSource


class TestRemoteCruiseButtons(unittest.TestCase):
  def setUp(self):
    self.dir = tempfile.mkdtemp()
    self.cmd = os.path.join(self.dir, "cmd.json")
    self.gap = Params().get("SccGapAdjust")
    self.m = CruiseStateManager()
    self.m.resume = None
    self.m.is_metric = True
    self.m.remote = RemoteButtonSource(command_file=self.cmd, long_delay=csm_mod.REMOTE_LONG_FRAMES)
    self.events, self.n = [], 0

  def tearDown(self):
    if self.gap is not None:
      Params().put("SccGapAdjust", self.gap)

  def press(self, cmd):
    self.n += 1
    self.events.append({"id": f"r{self.n}", "cmd": cmd, "ts": time.monotonic()})
    with open(self.cmd, "w") as f:
      json.dump({"events": self.events}, f)

  def step(self, wheel=0, frames=1):
    for _ in range(frames):
      cs = car.CarState.new_message()
      cs.vEgoCluster = 15.0
      self.m.update(cs, deque([0]), deque([wheel]), BUTTONS_DICT, available=True)

  def test_remote_does_not_engage(self):
    self.press("set")
    self.step(frames=20)
    self.press("res")
    self.step(frames=20)
    self.assertFalse(self.m.enabled)

  def test_short_long_gap_cancel_once_engaged(self):
    self.step(wheel=2, frames=3)  # the wheel's SET
    self.step(frames=2)
    self.assertTrue(self.m.enabled)
    kph = round(self.m.speed * 3.6)
    self.press("res")
    self.step(frames=20)
    self.assertEqual(round(self.m.speed * 3.6), kph + 1)
    self.press("res_long")
    self.step(frames=100)
    self.assertEqual(round(self.m.speed * 3.6), (kph + 1) // 10 * 10 + 10)
    bars = self.m.leadDistanceBars
    self.press("gap")
    self.step(frames=20)
    self.assertEqual(self.m.leadDistanceBars, bars - 1 if bars > 1 else 4)
    self.press("cancel")
    self.step(frames=20)
    self.assertFalse(self.m.enabled)

  def test_gap_long_press_steps_drive_mode(self):
    params = Params()
    saved = params.get("MyDrivingMode")
    try:
      params.put("MyDrivingMode", 3)
      bars = self.m.leadDistanceBars
      self.step(wheel=3, frames=75)  # the wheel's gap held past 70 frames
      self.step(frames=2)
      time.sleep(0.2)  # put_nonblocking
      self.assertEqual(params.get("MyDrivingMode"), 4)
      self.assertEqual(self.m.leadDistanceBars, bars)  # the gap stays
      self.step(wheel=3, frames=75)
      self.step(frames=2)
      time.sleep(0.2)
      self.assertEqual(params.get("MyDrivingMode"), 1)  # high -> eco
      self.step(wheel=3, frames=3)  # a short press: the gap
      self.step(frames=2)
      self.assertEqual(self.m.leadDistanceBars, bars - 1 if bars > 1 else 4)
      self.assertEqual(params.get("MyDrivingMode"), 1)
    finally:
      if saved is None:
        params.remove("MyDrivingMode")
      else:
        params.put("MyDrivingMode", saved)

  def test_wheel_wins(self):
    self.step(wheel=2, frames=3)
    self.step(frames=2)
    kph = round(self.m.speed * 3.6)
    self.press("res")
    self.step(wheel=2, frames=10)  # the wheel's SET held over the remote's RES
    self.step(frames=10)
    self.assertEqual(round(self.m.speed * 3.6), kph - 1)


class TestCameraVibration(unittest.TestCase):
  def test_cam_from_the_navi_ctrl_file(self):
    d = tempfile.mkdtemp()
    ctrl = os.path.join(d, "ctrl.json")
    with mock.patch.object(navi_controller, "S20_CTRL_FILE", ctrl):
      lim = navi_controller.SpeedLimiter()
      lim.haptic_feedback_speed_camera = True
      lim.active_cam_time = time.monotonic() - 20
      self.assertFalse(lim.get_cam_alert())  # no file
      with open(ctrl, "w") as f:
        json.dump({"t": time.time(), "source": "cam", "cap_kph": 60}, f)
      lim.s20_read = -1.0
      self.assertTrue(lim.get_cam_alert())  # 1.5 s of lane warning (wheel vibration)
      lim.haptic_feedback_speed_camera = False
      lim.active_cam_end_time = 0
      lim.prev_active_cam = False
      self.assertFalse(lim.get_cam_alert())  # the setting off


class TestVoiceRequest(unittest.TestCase):
  def test_voice_in_the_packet(self):
    from s20.glb import hud_remote
    from s20.hud import remote_hud
    d = tempfile.mkdtemp()
    voice = os.path.join(d, "voice.json")
    with open(voice, "w") as f:
      json.dump({"seq": 3, "ts": time.monotonic(), "mode": "ai", "call": False}, f)
    with mock.patch.object(hud_remote, "VOICE_FILE", voice), \
         mock.patch.object(hud_remote.voice_request, "__defaults__", (voice, time.monotonic)), \
         mock.patch.object(hud_remote.voice_is_call, "__defaults__", (voice,)):
      pkt = {}
      remote_hud.add_blinker(pkt)
    self.assertEqual((pkt.get("voiceReq"), pkt.get("voiceMode"), pkt.get("voiceCall")), (3, "ai", False))


if __name__ == "__main__":
  unittest.main()


class TestOvertakeUsesGlbHelper(unittest.TestCase):
  """the overtake lives only in g_blinker's DesireHelper: S20OvertakeSpeed > 0 picks it like NOO / the remote do"""

  def helper(self, values):
    from s20.glb import modeld_hook

    class P:
      def get(self, k):
        return values.get(k)

      def get_bool(self, k):
        return values.get(k) == b"1"

    h = modeld_hook.S20DesireHelper(object, params=P())
    with mock.patch("s20.glb.desire_helper.DesireHelper", object):
      h._check()
    return h.use_glb

  def test_overtake_alone(self):
    self.assertFalse(self.helper({}))
    self.assertFalse(self.helper({"S20OvertakeSpeed": b"0"}))
    self.assertTrue(self.helper({"S20OvertakeSpeed": b"10"}))
    self.assertTrue(self.helper({"NavigationOnOpenpilot": b"1"}))
