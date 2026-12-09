"""g_blinker's alert wording on master's alerts, and its speed camera / bump alert (s20/ui/glb_alerts.py)."""
import unittest

from s20.ui.glb_alerts import TABLE, present, words, navi_alert


class TestWords(unittest.TestCase):
  def test_table_from_g_blinker(self):
    self.assertGreater(len(TABLE), 100)
    self.assertEqual(TABLE["laneChange"]["warning"], ["차선변경중", "", "normal", "small", "none", 0])
    self.assertEqual(TABLE["slowingDownSpeed"]["permanent"], ["과속카메라감지 감속중", "", "normal", "small", "none", 0])
    self.assertEqual(TABLE["steerTempUnavailableSilent"]["warning"], ["MDPS Fault", "", "critical", "small", "none", 0])
    self.assertEqual(TABLE["preLaneChangeLeft"], {})  # g_blinker hid it
    self.assertEqual(TABLE["wrongGear"]["softDisable"],  # a callback (user_soft_disable_alert)
                     ["openpilot will disengage", "Gear not D", "userPrompt", "full", "none", 0])

  def test_master_alert_in_g_blinker_words(self):
    self.assertEqual(words("laneChange/warning", "Changing Lanes", ""), ("차선변경중", ""))
    self.assertEqual(words("laneChangeBlocked/warning", "Car Detected in Blindspot", ""), ("후측방감지", ""))
    self.assertEqual(words("reverseGear/permanent", "Reverse\nGear", ""), ("기어후진", ""))
    self.assertEqual(words("calibrationIncomplete/permanent", "Calibrating: 42%", "Drive Above 25 km/h"),
                     ("캘리중: 42%", "25 km/h 이상으로 주행하세요"))

  def test_presented_as_g_blinker(self):
    # colour, size and sound from g_blinker: the MDPS warning red without a sound, FCW without a sound
    self.assertEqual(present("steerTempUnavailableSilent/warning", "Steering Assist Temporarily Unavailable", "",
                             "userPrompt", "small", "prompt"), ("MDPS 고장", "", "critical", "small", "none"))
    self.assertEqual(present("fcw/permanent", "BRAKE!", "Risk of Collision", "critical", "full", "warningSoft")[2:],
                     ("critical", "full", "none"))
    self.assertEqual(present("ldw/permanent", "Lane Departure Detected", "", "userPrompt", "small", "prompt")[4], "none")
    self.assertEqual(present("buttonEnable/enable", "", "", "normal", "none", "engage"), ("", "", "normal", "none", "engage"))

  def test_hidden_as_g_blinker(self):
    for a in (("preLaneChangeLeft/warning", "Steer Left", "Confirm Lane Change"),  # g_blinker: {}
              ("steerSaturated/warning", "Take Control", "Turn Exceeds Steering Limit"),  # g_blinker: size none
              ("cameraFrameRate/permanent", "Camera Frame Rate Low", ""),
              ("brakeHold/warning", "Brake Hold Active", "")):  # g_blinker has the event, not this alert
      t1, t2, _, size, sound = present(*a, "userPrompt", "mid", "promptRepeat")
      self.assertEqual((t1, t2, size, sound), ("", "", "none", "none"), a)

  def test_refusals_and_disengagements_keep_their_reason(self):
    # g_blinker had no such alert for the event: its form, the reason kept
    self.assertEqual(present("controlsMismatch/noEntry", "openpilot Unavailable", "Controls Mismatch", "normal", "mid", "refuse"),
                     ("오픈파일럿 사용불가", "제어 불일치", "normal", "mid", "refuse"))
    self.assertEqual(present("cameraFrameRate/softDisable", "TAKE CONTROL", "Camera Frame Rate Low", "userPrompt", "full",
                             "warningSoft")[2:], ("userPrompt", "full", "none"))
    self.assertEqual(present("steerTimeLimit/softDisable", "TAKE CONTROL", "Vehicle Steering Time Limit", "userPrompt",
                             "full", "warningSoft")[2:], ("userPrompt", "full", "none"))  # master only

  def test_master_names(self):
    self.assertEqual(present("s20SignalStop/warning", "Stopping for Red Light", "")[0], "신호 감속정지중입니다.")
    self.assertEqual(present("s20SignalGo/warning", "Green Light, Going", "")[0], "출발합니다.")
    # selfdrived adds them as permanent alerts: shown (on the Remote HUD) as g_blinker's warnings, not hidden
    self.assertEqual(present("s20SignalStop/permanent", "신호 정지", "")[:4], ("신호 감속정지중입니다.", "", "normal", "small"))
    self.assertEqual(present("s20SignalGo/permanent", "신호 출발", "")[:4], ("출발합니다.", "", "normal", "small"))
    self.assertEqual(present("reverseGear/userDisable", "Reverse Gear", "", "normal", "full", "none")[:4],
                     ("기어후진", "", "normal", "full"))
    self.assertEqual(present("selfdriveInitializing/noEntry", "openpilot Unavailable", "System Initializing")[3], "mid")

  def test_gc_pilot_own_alerts_stay(self):
    self.assertEqual(present("personalityChanged/warning", "Cruise Gap: 3", "", "normal", "small", "none"),
                     ("차간 거리 3단계", "", "normal", "small", "none"))
    self.assertEqual(present("belowSteerSpeed/warning", "Steer Unavailable Below 30 km/h", "", "userPrompt", "small",
                             "prompt")[2:], ("userPrompt", "small", "prompt"))

  def test_unknown_keeps_master(self):
    self.assertEqual(words("someNewMasterEvent/warning", "A", "B"), ("A", "B"))
    self.assertEqual(words("", "", ""), ("", ""))


class TestNaviAlert(unittest.TestCase):
  def test_camera_and_bump(self):
    cam = {"source": "cam", "cap_kph": 62.0, "active": True}
    self.assertEqual(navi_alert(cam, 80.0, True), "과속카메라감지 감속중")
    self.assertEqual(navi_alert(cam, 80.0, False), "과속카메라감지")  # not slowing: g_blinker's Notice
    self.assertEqual(navi_alert(dict(cam, active=False), 80.0, True), "과속카메라감지")  # speed control off
    self.assertEqual(navi_alert(cam, 60.0, True), "")  # already below the limit
    self.assertEqual(navi_alert({"source": "bump", "cap_kph": 35.0, "active": True}, 50.0, True), "과속방지턱감지 감속중")
    self.assertEqual(navi_alert({"source": "section", "cap_kph": 80.0, "active": True}, 95.0, True), "과속카메라감지 감속중")
    self.assertEqual(navi_alert(None, 80.0, True), "")
    self.assertEqual(navi_alert({"source": "", "cap_kph": 0}, 80.0, True), "")


if __name__ == "__main__":
  unittest.main()


class TestOwnText(unittest.TestCase):
  """locationd / paramsd errors: g_blinker's form, master's reason (not g_blinker's "Sensor Data Invalid")"""

  def test_locationd_keeps_its_reason(self):
    from s20.ui.glb_alerts import present
    t1, t2, st, sz, snd = present("locationdTemporaryError/softDisable", "TAKE CONTROL IMMEDIATELY", "locationd Temporary Error",
                                  "userPrompt", "full", "warningSoft")
    self.assertEqual((t1, t2, st, sz, snd), ("", "위치 추정 일시 오류", "userPrompt", "full", "none"))
    t1, t2, *_ = present("locationdTemporaryError/noEntry", "openpilot Unavailable", "locationd Temporary Error")
    self.assertEqual(t2, "위치 추정 일시 오류")
    self.assertNotIn("센서", t1 + t2)

  def test_paramsd_keeps_its_reason(self):
    from s20.ui.glb_alerts import present
    _, t2, *_ = present("paramsdTemporaryError/softDisable", "TAKE CONTROL IMMEDIATELY", "paramsd Temporary Error",
                        "userPrompt", "full", "warningSoft")
    self.assertEqual(t2, present("x/softDisable", "", "paramsd Temporary Error")[1])
