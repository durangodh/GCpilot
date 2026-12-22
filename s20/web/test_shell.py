import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from s20.web import gcweb, shell
from s20.web.test_gcweb import FakeParams, FakeState


def ready(**snap):
  p = FakeParams()
  p.put_bool("GcWebShell", True)
  return FakeState(**{"known": True, **snap}), p


class TestChecks(unittest.TestCase):
  def usb(self, *ids):
    d = tempfile.mkdtemp()
    for i, (v, p) in enumerate(ids):
      os.mkdir(os.path.join(d, str(i)))
      for name, x in (("idVendor", v), ("idProduct", p)):
        with open(os.path.join(d, str(i), name), "w") as f:
          f.write(x + "\n")
    return shell.panda_text(shell.kernel_usb_ids(d))

  def test_panda(self):
    hub = ("1d6b", "0002")
    self.assertIn("판다가 보입니다", self.usb(hub, ("3801", "ddcc")))
    self.assertIn("판다가 보입니다", self.usb(hub, ("bbaa", "ddcc")))  # an old firmware's id
    self.assertIn("복구 모드", self.usb(hub, ("0483", "df11")))
    self.assertIn("안 보입니다", self.usb(hub))
    self.assertIn("1d6b:0002", self.usb(hub))
    self.assertIn("확인할 수 없습니다", shell.panda_text(shell.kernel_usb_ids("/nowhere")))

  def test_panda_listed_as_pandad_does(self):
    class Device:
      getVendorID = staticmethod(lambda: 0x3801)
      getProductID = staticmethod(lambda: 0xddcc)

    class Context:
      __enter__ = lambda self: self
      __exit__ = lambda self, *_a: None
      getDeviceList = staticmethod(lambda skip_on_error: [Device])
    with mock.patch("usb1.USBContext", Context):
      self.assertEqual(shell.usb_ids(), [("3801", "ddcc")])
      self.assertIn("정상 펌웨어", shell.check("panda", FakeParams(), {})[1])
    with mock.patch("usb1.USBContext", side_effect=OSError), mock.patch.object(shell, "kernel_usb_ids", return_value=[("0483", "df11")]):
      self.assertIn("복구 모드", shell.check("panda", FakeParams(), {})[1])

  def test_the_others(self):
    p = FakeParams()
    self.assertIn("자동 인식", shell.check("car", p, {})[1])
    p.put("SelectedCar_v2", "Genesis G80 2018-19")
    self.assertIn("G80", shell.check("car", p, {})[1])
    p.put("GitBranch", "some_branch")
    self.assertIn("some_branch", shell.check("version", p, gcweb.software(p))[1])
    self.assertIn("GB", shell.check("disk", p, {})[1])
    self.assertEqual(shell.check("rm", p, {})[0], 400)
    for name, _ in shell.CHECKS:
      self.assertEqual(shell.check(name, p, gcweb.software(p))[0], 200)


class TestCommands(unittest.TestCase):
  def test_only_when_the_phone_allows_it_and_the_car_is_stopped(self):
    marker = os.path.join(tempfile.mkdtemp(), "ran")
    state, p = ready()
    for s, params in ((state, FakeParams()), (ready(known=False)[0], p), (ready(engaged=True)[0], p), (ready(moving=True)[0], p)):
      self.assertEqual(shell.run("touch " + marker, s, params)[0], 409)
    self.assertFalse(os.path.exists(marker))
    self.assertEqual(shell.run("touch " + marker, state, p), (200, "(결과 없음)"))
    self.assertTrue(os.path.exists(marker))

  def test_the_web_cannot_switch_it_on(self):
    from s20.web import catalog
    self.assertNotIn(shell.SHELL_KEY, [r["key"] for r in catalog.screen_rows()])

  def test_output_errors_and_input(self):
    state, p = ready()
    self.assertEqual(shell.run("echo a | tr a b; echo 오류 >&2", state, p), (200, "b\n오류"))
    self.assertIn("코드 3", shell.run("exit 3", state, p)[1])
    self.assertIn("not found", shell.run("Isusb", state, p)[1])
    self.assertEqual(shell.run("cat", state, p), (200, "(결과 없음)"))  # no keyboard: ends at once
    self.assertEqual(shell.run("printf '\\033[31mred\\033[0m'", state, p)[1], "red")
    self.assertEqual(len(shell.run("head -c 150000 /dev/zero | tr '\\0' x", state, p)[1]), 150000)
    for bad in (None, "", "  ", 3, "a" * 2001, "a\0b"):
      self.assertEqual(shell.run(bad, state, p)[0], 400)

  def test_stopped_with_all_it_started(self):
    state, p = ready()
    d = tempfile.mkdtemp()
    t = time.monotonic()
    self.assertIn("지나 멈췄습니다", shell.run(f"echo first; (sleep 1.5; touch {d}/late) & sleep 9", state, p, timeout=.5)[1])
    self.assertIn("너무 길어", shell.run("yes", state, p)[1])
    self.assertEqual(shell.run(f"(sleep 1.5; touch {d}/late) & echo done", state, p)[1], "done")
    self.assertLess(time.monotonic() - t, 4)
    time.sleep(1.8)
    self.assertEqual(os.listdir(d), [])

  def test_stopped_once_the_car_moves(self):
    state, p = ready()
    threading.Timer(.4, lambda: state.snap.update(moving=True)).start()
    t = time.monotonic()
    self.assertIn("멈췄습니다: 차를 세우거나", shell.run("sleep 9", state, p)[1])
    self.assertLess(time.monotonic() - t, 3)

  def test_one_at_a_time(self):
    state, p = ready()
    done = []
    t = threading.Thread(target=lambda: done.append(shell.run("sleep .6; echo one", state, p)))
    t.start()
    time.sleep(.2)
    self.assertEqual(shell.run("echo two", state, p)[0], 409)
    t.join()
    self.assertEqual(done, [(200, "one")])
    self.assertEqual(shell.run("echo two", state, p), (200, "two"))

  def test_secrets_are_not_shown(self):
    state, p = ready()
    p.put("GcWebPassword", "abcdefghjk")
    token = "ghp_" + "a1" * 18
    out = shell.run(f"echo https://me:{token}@github.com; echo {token}; echo pk.{'x1' * 20}.y; echo pw abcdefghjk", state, p)[1]
    self.assertEqual(out.splitlines(), ["https://***@github.com", "***", "***", "pw ***"])


if __name__ == "__main__":
  unittest.main()
