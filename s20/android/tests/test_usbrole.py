"""
usbrole.sh (the USB-C port's role: host for a panda, device for a PC or a charger) against a fake kernel: sysfs files
in a temporary folder, and a thread playing the hardware (a panda that shows up on the bus once the phone is host, a PC
that sets the phone up once it is device). Waits made short (USB_TICK).
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "usbrole.sh")
TICK = 0.01


class Fake:
  def __init__(self, root):
    self.root = root
    self.typec = os.path.join(root, "typec")
    self.psy = os.path.join(root, "psy")
    self.dev = os.path.join(root, "usb")
    self.mode = os.path.join(root, "mode")
    self.udc = os.path.join(root, "udc_state")
    self.host_only = os.path.join(root, "usb_host")
    for d in (self.typec, os.path.join(self.typec, "port0"), os.path.join(self.psy, "battery"), os.path.join(self.psy, "ac"),
              os.path.join(self.dev, "usb1")):
      os.makedirs(d, exist_ok=True)
    self.put(os.path.join(self.dev, "usb1", "idVendor"), "1d6b")  # the root hub: not a device
    self.put(self.mode, "none")
    self.put(self.udc, "not attached")
    self.put(os.path.join(self.psy, "ac", "online"), "0")
    self.put(os.path.join(self.psy, "battery", "online"), "0")
    self.put(os.path.join(self.typec, "port0", "power_role"), "[source] sink")
    self.writes = []
    self.stop = threading.Event()
    self.on_host = None  # what the hardware does once the phone is host / device
    self.on_peripheral = None

  def env(self, **kw):
    e = dict(os.environ, USB_ROLE=self.mode, UDC_STATE=self.udc, TYPEC=self.typec, PSY=self.psy, USB_DEV=self.dev,
             USB_HOST_ONLY=self.host_only, USB_TICK=str(TICK), USB_LOOP=str(TICK))
    e.update({k: str(v) for k, v in kw.items()})
    return e

  @staticmethod
  def put(path, text):
    with open(path, "w") as f:
      f.write(text + "\n")

  def get(self, path):
    with open(os.path.join(self.root, path)) as f:
      return f.read().strip()

  def cable(self, on=True):
    p = os.path.join(self.typec, "port0-partner")
    if on:
      os.makedirs(p, exist_ok=True)
    elif os.path.isdir(p):
      os.rmdir(p)

  def device(self, name="1-1", vid="3801"):
    os.makedirs(os.path.join(self.dev, name), exist_ok=True)
    self.put(os.path.join(self.dev, name, "idVendor"), vid)
    os.makedirs(os.path.join(self.dev, name + ":1.0"), exist_ok=True)  # its interface: no idVendor

  def hardware(self):
    last = None
    while not self.stop.is_set():
      try:
        with open(self.mode) as f:
          m = f.read().strip()
      except FileNotFoundError:
        m = ""
      if m and m != last:  # empty: caught between the truncate and the write of `echo x > file`
        self.writes.append(m)
        last = m
        if m == "host" and self.on_host:
          self.on_host()
        if m == "peripheral" and self.on_peripheral:
          self.on_peripheral()
      time.sleep(TICK / 4)


class TestUsbRole(unittest.TestCase):
  SHELL = "sh"

  def setUp(self):
    self.tmp = tempfile.mkdtemp()
    self.k = Fake(self.tmp)
    self.t = threading.Thread(target=self.k.hardware, daemon=True)

  def tearDown(self):
    self.k.stop.set()
    if self.t.is_alive():
      self.t.join()
    shutil.rmtree(self.tmp)

  def run_sh(self, body, **env):
    if not self.t.is_alive():  # the hardware from the state the test set up
      self.t.start()
      time.sleep(TICK)
    r = subprocess.run([self.SHELL, "-c", f'. "{SCRIPT}"; {body}'], env=self.k.env(**env), capture_output=True, text=True, timeout=60)
    self.assertEqual(r.stderr, "")
    time.sleep(TICK)  # the hardware thread sees the last write
    return r.stdout

  def loop(self, rounds):
    return self.run_sh("loop", USB_ROUNDS=rounds)

  def test_black_panda_found_as_host(self):
    # the panda powers the phone: the kernel made the phone a device, nothing shows up until the phone is host
    self.k.put(self.k.mode, "peripheral")
    self.k.on_host = lambda: self.k.device()
    self.k.cable()
    out = self.loop(2)
    self.assertEqual(self.k.get("mode"), "host")
    self.assertIn("usb: host (looking for a panda)", out)
    self.assertNotIn("peripheral (", out)  # already device: not written again
    self.assertEqual(self.k.writes, ["peripheral", "host"])

  def test_panda_already_there(self):
    # an OTG cable: the kernel made the phone host and the panda is on the bus: left as is
    self.k.put(self.k.mode, "host")
    self.k.device()
    self.k.cable()
    self.loop(3)
    self.assertEqual(self.k.writes, ["host"])

  def test_pc_left_as_device(self):
    self.k.put(self.k.mode, "peripheral")
    self.k.put(self.k.udc, "configured")
    self.k.cable()
    out = self.loop(3)
    self.assertEqual(self.k.writes, ["peripheral"])
    self.assertNotIn("usb: host", out)

  def test_pc_after_device(self):
    # the kernel left the controller off ("none"); as device a PC sets the phone up: no host try
    self.k.on_peripheral = lambda: self.k.put(self.k.udc, "configured")
    self.k.cable()
    out = self.loop(2)
    self.assertEqual(self.k.writes, ["none", "peripheral"])
    self.assertIn("usb: peripheral (nothing in 4 s: a PC?)", out)

  def test_charger_back_to_device(self):
    self.k.put(self.k.psy + "/ac/online", "1")  # power, no data
    out = self.loop(2)
    self.assertEqual(self.k.writes, ["none", "peripheral", "host", "peripheral"])
    self.assertIn("usb: peripheral (no USB device in 10 s: a charger)", out)

  def test_red_panda_power_first(self):
    # the red panda's 5 V (charger type TIMEOUT) before anything on the bus: host at once, and the input limit raised
    self.k.put(self.k.mode, "peripheral")
    self.k.put(self.k.psy + "/battery/online", "30")
    self.k.on_host = lambda: self.k.device()
    self.k.cable()
    out = self.loop(3)
    self.assertEqual(self.k.writes, ["peripheral", "host"])
    self.assertEqual(self.k.get("psy/battery/hv_charger_set"), "1")
    self.assertEqual(out.count("input limit raised"), 1)  # once, not every round

  def test_unplugged_while_waiting(self):
    self.k.put(self.k.mode, "peripheral")
    self.k.cable()
    threading.Timer(0.05, self.k.cable, (False,)).start()
    t = time.monotonic()
    self.run_sh("attach")
    self.assertLess(time.monotonic() - t, 50 * TICK)
    self.assertEqual(self.k.writes, ["peripheral"])

  def test_only_on_a_new_connection(self):
    # the role is set when the cable comes in, not every round: a PC that comes later is not fought over
    self.k.put(self.k.mode, "peripheral")
    self.k.on_host = lambda: self.k.device()
    self.k.cable()
    out = self.loop(40)
    self.assertEqual(out.count("usb: host"), 1)

  def test_host_always(self):
    open(self.k.host_only, "w").close()
    self.k.put(self.k.mode, "peripheral")
    self.k.put(self.k.udc, "configured")  # even with a PC
    self.k.cable()
    out = self.loop(1)
    self.assertEqual(self.k.get("mode"), "host")
    self.assertIn("host always", out)

  def test_no_cable_nothing_written(self):
    self.loop(3)
    self.assertEqual(self.k.writes, ["none"])

  def test_kernel_without_the_mode_file(self):
    os.remove(self.k.mode)
    self.k.cable()
    out = self.run_sh("loop", USB_ROUNDS=1, USB_ROLE=self.k.mode)
    self.assertIn("missing: role not switched", out)
    self.assertFalse(os.path.exists(self.k.mode))

  def test_input_limit_with_power_from_the_panda(self):
    # charger type NONE, the phone taking power (sink, 5.1 V) from a panda on the bus: raised after 4 rounds, once
    self.k.put(self.k.mode, "host")
    self.k.device()
    self.k.put(self.k.psy + "/battery/online", "1")
    self.k.put(self.k.psy + "/battery/vbyp_voltage", "5100")
    self.k.put(self.k.typec + "/port0/power_role", "source [sink]")
    self.k.cable()
    hv = self.k.psy + "/battery/hv_charger_set"
    self.loop(3)
    self.assertFalse(os.path.exists(hv))
    out = self.loop(10)
    self.assertEqual(self.k.get("psy/battery/hv_charger_set"), "1")
    self.assertEqual(out.count("input limit raised"), 1)
    self.assertIn("5100 mV", out)

  def test_no_input_limit_when_the_phone_gives_power(self):
    self.k.put(self.k.mode, "host")
    self.k.device()
    self.k.put(self.k.psy + "/battery/online", "1")
    self.k.put(self.k.psy + "/battery/vbyp_voltage", "5100")
    self.k.cable()  # power_role "[source] sink"
    self.loop(8)
    self.assertFalse(os.path.exists(self.k.psy + "/battery/hv_charger_set"))

  def test_power_changes_logged(self):
    # every change of the supplies once (why the phone did or did not come on with the car); the battery level alone not
    bat = self.k.psy + "/battery/"
    self.k.put(bat + "online", "30")
    self.k.put(bat + "status", "Charging")
    self.k.put(bat + "capacity", "80")
    threading.Timer(0.1, self.k.put, (bat + "capacity", "81")).start()
    threading.Timer(0.2, self.k.put, (bat + "status", "Full")).start()
    out = self.loop(40)
    lines = [ln for ln in out.splitlines() if "usb: power" in ln]
    self.assertEqual(len(lines), 2, out)
    self.assertIn("charger type 30 (TIMEOUT: a panda's 5 V)", lines[0])
    self.assertIn("battery Charging 80 %", lines[0])
    self.assertIn("battery Full 81 %", lines[1])

  def test_power_line(self):
    self.k.put(self.k.psy + "/battery/online", "21")
    out = subprocess.run(["sh", SCRIPT, "power"], env=self.k.env(), capture_output=True, text=True, check=True).stdout
    self.assertIn("charger type 21 (OTG: the phone powers the cable)", out)
    self.assertIn("in: ac 0", out)


@unittest.skipUnless(shutil.which("mksh"), "needs mksh")
class TestUsbRoleMksh(TestUsbRole):
  SHELL = "mksh"  # Android's /system/bin/sh


if __name__ == "__main__":
  unittest.main()
