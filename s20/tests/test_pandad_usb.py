"""pandad on the S20 (S20 env): the red panda is an external USB device. flash_panda_usb flashes it over USB through
its bootstub, or writes the bootstub first when it only shows up in DFU; main() takes this path instead of the comma
devices' internal-panda GPIO recovery. Mocked panda, no hardware."""
import os
import unittest
from unittest import mock

os.environ.setdefault("S20", "1")
try:
  import usb1  # noqa: F401  (libusb; on the phone it is there)
except ImportError:
  import sys
  sys.modules["usb1"] = mock.MagicMock()
from openpilot.selfdrive.pandad import pandad  # noqa: E402


class FakePanda:
  flashed = 0
  bootstub = False  # our firmware started after the flash (a factory bootstub would stay in it)

  def __init__(self, *a, **k):
    pass

  def __enter__(self):
    return self

  def __exit__(self, *a):
    return False

  def flash(self):
    FakePanda.flashed += 1


class FakeDFU:
  recovered = 0

  def __init__(self, serial):
    pass

  def __enter__(self):
    return self

  def __exit__(self, *a):
    return False

  def recover(self):
    FakeDFU.recovered += 1


class TestPandadUsb(unittest.TestCase):
  def setUp(self):
    FakePanda.flashed = 0
    FakeDFU.recovered = 0

  def patched(self, panda_list, dfu_list, wait=True):
    P = mock.MagicMock(side_effect=FakePanda)
    P.list = mock.MagicMock(return_value=panda_list)
    P.wait_for_panda = mock.MagicMock(return_value=wait)
    D = mock.MagicMock(side_effect=FakeDFU)
    D.list = mock.MagicMock(return_value=dfu_list)
    return mock.patch.multiple(pandad, Panda=P, PandaDFU=D)

  def test_app_running_old_firmware_is_flashed_over_usb(self):
    with self.patched(["abc"], []):
      pandad.flash_panda_usb()
    self.assertEqual(FakePanda.flashed, 1)
    self.assertEqual(FakeDFU.recovered, 0)

  def test_dfu_only_gets_the_bootstub_then_the_app(self):
    with self.patched([], ["dfu1"]):
      pandad.flash_panda_usb()
    self.assertEqual(FakeDFU.recovered, 1)
    self.assertEqual(FakePanda.flashed, 1)

  def test_no_comeback_raises(self):
    with self.patched(["abc"], [], wait=False):
      with self.assertRaises(AssertionError):
        pandad.flash_panda_usb()

  def test_main_uses_the_usb_path_on_the_s20(self):
    src = open(pandad.__file__).read()
    self.assertIn("flash_panda_usb() if S20 else flash_panda()", src)
    self.assertTrue(pandad.S20)


if __name__ == "__main__":
  unittest.main()
