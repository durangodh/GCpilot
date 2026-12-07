import json, os, tempfile, unittest

from s20.navi.navi_events import NaviEvents
from s20.ui.glb_alerts import words


class TestNaviEvents(unittest.TestCase):
  def setUp(self):
    self.path = os.path.join(tempfile.mkdtemp(), "ctrl.json")
    self.ne = NaviEvents(self.path)
    self.t = 0.0

  def ctrl(self, **kw):
    with open(self.path, "w") as f:
      json.dump(dict({"source": "cam", "cap_kph": 60.0, "enabled": True, "t": 1000.0}, **kw), f)

  def step(self, v, eng):
    self.t += 1.0
    return self.ne.update(v, eng, now=self.t, wall=1000.0)

  def test_engaged_sequence(self):
    self.ctrl()
    self.assertEqual(self.step(80, True), "slowingDownSpeedSound")
    self.assertEqual(self.step(80, True), "slowingDownCamera")
    self.assertEqual(self.step(55, True), "")
    self.assertEqual(self.step(80, True), "slowingDownCamera")  # same zone: no second long alert

  def test_notice_and_bump(self):
    self.ctrl(source="bump", cap_kph=30.0)
    self.assertEqual(self.step(50, False), "speedBumpNotice")
    self.ctrl(source="bump", cap_kph=30.0, enabled=False)
    self.assertEqual(self.step(50, True), "speedBumpNotice")

  def test_stale_or_none(self):
    self.ctrl(t=900.0)
    self.assertEqual(self.step(80, True), "")
    self.ctrl(source="", cap_kph=0.0)
    self.assertEqual(self.step(80, True), "")
    os.remove(self.path)
    self.assertEqual(self.step(80, True), "")

  def test_glb_words(self):
    self.assertEqual(words("slowingDownCamera/permanent", "과속카메라감지 감속중", "")[0], "과속카메라감지 감속중")
    self.assertEqual(words("speedBumpNotice/permanent", "과속방지턱감지", "")[0], "과속방지턱감지")


if __name__ == "__main__":
  unittest.main()
