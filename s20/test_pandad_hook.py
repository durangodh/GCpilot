"""pandad_hook: the panda's state written down on each connection, a reset only on the first one with the car off."""
import os, tempfile, unittest

from s20.pandad_hook import on_connect

HEALTH = {"ignition_line": False, "ignition_can": False, "safety_mode": 0, "safety_param": 0, "heartbeat_lost": False,
          "voltage": 12400, "uptime": 50, "faults": 0, "car_harness_status": 1, "som_reset_triggered": False,
          "nmi_reset": False, "hardfault_reset": False}


def fake_panda(health, resets):
  class P:
    def __init__(self, cli=False): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def health(self): return dict(health)
    def reset(self, reconnect=True): resets.append(reconnect)
  return P


class Params:
  def __init__(self): self.set = {}
  def put_bool(self, k, v): self.set[k] = v


class TestPandadHook(unittest.TestCase):
  def setUp(self):
    self.dir = tempfile.mkdtemp()
    self.log = os.path.join(self.dir, "log", "panda_connect.log")

  def read(self):
    with open(self.log) as f:
      return f.read().splitlines()

  def test_first_with_car_off_resets(self):
    resets = []
    on_connect(True, fake_panda(HEALTH, resets), Params(), self.log)
    self.assertEqual(resets, [True])
    self.assertIn("reset (car off)", self.read()[-1])

  def test_first_with_car_on_does_not_reset(self):
    for key in ("ignition_line", "ignition_can"):
      resets = []
      on_connect(True, fake_panda(dict(HEALTH, **{key: True}), resets), Params(), self.log)
      self.assertEqual(resets, [])
      self.assertIn("not reset (car on", self.read()[-1])

  def test_again_logs_only(self):
    resets, params = [], Params()
    on_connect(False, fake_panda(dict(HEALTH, heartbeat_lost=True, nmi_reset=True), resets), params, self.log)
    self.assertEqual(resets, [])
    self.assertEqual(params.set, {"PandaHeartbeatLost": True})
    line = self.read()[-1]
    self.assertIn("connected again", line)
    self.assertIn("heartbeat lost 1", line)
    self.assertIn("resets nmi_reset", line)

  def test_failure_is_logged_not_raised(self):
    class Broken:
      def __init__(self, cli=False): raise OSError("LIBUSB_ERROR_NO_DEVICE")
    on_connect(True, Broken, Params(), self.log)
    self.assertIn("panda check failed", self.read()[-1])

  def test_log_keeps_last_lines(self):
    for _ in range(310):
      on_connect(False, fake_panda(HEALTH, []), Params(), self.log)
    self.assertEqual(len(self.read()), 300)


if __name__ == "__main__":
  unittest.main()
