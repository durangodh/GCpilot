import time
import unittest
from unittest import mock

from s20.clock import openpilot_ns

S = 1_000_000_000


def clocks(boot, mono):
  return mock.patch.object(time, "clock_gettime_ns", lambda c: boot if c == time.CLOCK_BOOTTIME else mono)


class TestClock(unittest.TestCase):
  def test_never_slept_unchanged(self):
    with clocks(100 * S, 100 * S):
      self.assertEqual(openpilot_ns(100 * S - 20_000_000), 100 * S - 20_000_000)

  def test_boottime_moved_back_by_the_sleep(self):
    # slept 600 s: a sensor event 20 ms ago in CLOCK_BOOTTIME is 20 ms before monotonic now
    with clocks(1000 * S, 400 * S):
      self.assertEqual(openpilot_ns(1000 * S - 20_000_000), 400 * S - 20_000_000)

  def test_monotonic_left_alone(self):
    with clocks(1000 * S, 400 * S):
      self.assertEqual(openpilot_ns(400 * S - 20_000_000), 400 * S - 20_000_000)


if __name__ == "__main__":
  unittest.main()
