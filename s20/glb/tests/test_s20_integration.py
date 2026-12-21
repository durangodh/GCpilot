"""Phone ROM wiring of the reference's lane change helper, with the real modules (no stubs): the HUD / Bluetooth
remote's lane press (s20/glb/hud_remote.py journal) as its remote command, the auto turn control (carrotMan) and
s20Noo for the ESP32 blinker (s20/glb/modeld_hook.py), and bcan_blinker's view of the ROM's messages."""
import json, os, tempfile, time, unittest

from cereal import log
from opendbc.car.structs import car

from s20.glb.hud_remote import RemoteLaneChangeSource
from s20.glb.modeld_hook import RemoteLaneReader, atc_lamp, fill_blinker_bridge
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper

LCS, D = log.LaneChangeState, log.Desire


def model(lane_half_width=1.8, edge=4 * 3.6):
  m = log.Event.new_message().init("modelV2")
  xs = [float(i * 3) for i in range(33)]
  lines = m.init("laneLines", 4)
  for line, y in zip(lines, (-3 * lane_half_width, -lane_half_width, lane_half_width, 3 * lane_half_width), strict=True):
    line.x, line.y, line.z, line.t = xs, [y] * 33, [0.0] * 33, [x / 20 for x in xs]
  m.laneLineProbs = [0.9] * 4
  m.laneLineStds = [0.1] * 4
  edges = m.init("roadEdges", 2)
  for e, y in zip(edges, (-edge, edge), strict=True):  # wide road: lanes on both sides
    e.x, e.y, e.z, e.t = xs, [y] * 33, [0.0] * 33, [x / 20 for x in xs]
  m.roadEdgeStds = [0.2, 0.2]
  for name in ("position", "velocity", "orientation", "orientationRate", "acceleration"):
    xyz = m.init(name)
    xyz.x, xyz.y, xyz.z, xyz.t = (xs if name == "position" else [0.0] * 33), [0.0] * 33, [0.0] * 33, [x / 20 for x in xs]
  m.meta.desireState = [0.0] * 8
  return m


def carstate(kph=80.0):
  cs = car.CarState.new_message()
  cs.vEgo = kph / 3.6
  cs.gearShifter = car.CarState.GearShifter.drive
  cs.canValid = True
  return cs


def carrot_man(atc_type="", dist=0, info=-1):
  cm = log.Event.new_message().init("carrotMan")
  cm.atcType, cm.xDistToTurn, cm.xTurnInfo = atc_type, dist, info
  return cm


RADAR = log.Event.new_message().init("radarState")


class TestS20Wiring(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.lane_file = os.path.join(self.tmp.name, "lane.json")

  def tearDown(self):
    self.tmp.cleanup()

  def helper(self):
    dh = DesireHelper(fingerprint="HYUNDAI_GENESIS", boundary_indicator_supported=True)
    dh.bluetooth_commands = RemoteLaneReader(RemoteLaneChangeSource(self.lane_file))
    return dh

  def run_frames(self, dh, n, cs=None, cm=None, md=None):
    states = []
    for _ in range(n):
      dh.update(cs or carstate(), md or model(), True, 0.0, cm or carrot_man(), RADAR, indicator_valid=True,
                assistant_valid=True, atc_valid=True)
      states.append(dh.lane_change_state)
    return states

  def test_remote_reader_once_per_press(self):
    reader = RemoteLaneReader(RemoteLaneChangeSource(self.lane_file))
    self.assertIsNone(reader.read())
    with open(self.lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": -1}, f)
    self.assertEqual(reader.read(), "laneLeft")
    self.assertIsNone(reader.read())  # the same press
    with open(self.lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": 1}, f)
    self.assertIsNone(reader.read(allowed=False))  # not allowed now: dropped, not kept for later
    self.assertIsNone(reader.read())

  def test_remote_lane_change_left(self):
    dh = self.helper()
    self.run_frames(dh, 5)
    with open(self.lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": -1}, f)
    seen = []
    for _ in range(40):
      self.run_frames(dh, 1)
      seen.append((dh.lane_change_state, dh.lane_change_direction))
    self.assertIn((LCS.laneChangeStarting, log.LaneChangeDirection.left), seen)

  def test_atc_turn_lamp(self):
    dh = self.helper()
    cm = carrot_man("turn left", 40, 1)
    self.run_frames(dh, 3, cs=carstate(20), cm=cm)
    self.assertEqual(dh.desire, D.turnLeft)
    msg = log.Event.new_message().init("s20Noo")
    fill_blinker_bridge(msg, dh)
    self.assertTrue(msg.active)
    self.assertEqual((msg.nooTurnDirection, msg.nooLaneChangeDirection), (-1, 0))
    self.assertEqual(msg.nooLaneChangeReason, "turn left")

  def test_atc_fork_lane_change_lamp(self):
    dh = self.helper()
    cm = carrot_man("fork right", 150, 4)
    states = self.run_frames(dh, 3, cm=cm)
    self.assertEqual(states[-1], LCS.preLaneChange)
    self.assertEqual(dh.lane_change_direction, log.LaneChangeDirection.right)
    # no lamp before the lane change runs: the car reads its lamp back as the driver's blinker
    self.assertEqual(atc_lamp(dh), (0, 0))
    for _ in range(200):
      if self.run_frames(dh, 1, cm=cm)[-1] == LCS.laneChangeStarting:
        break
    self.assertEqual(dh.lane_change_state, LCS.laneChangeStarting)
    self.assertEqual(atc_lamp(dh), (0, 1))

  def test_atc_lane_change_speed_is_its_own(self):
    # LaneChangeSpeedMin (the driver's) and AtcLaneChangeSpeedMin (the auto turn control's), km/h params
    cm = carrot_man("fork right", 150, 4)
    dh = self.helper()
    self.assertEqual(self.run_frames(dh, 3, cs=carstate(25), cm=cm)[-1], LCS.off)  # 30 km/h by default
    dh = self.helper()
    dh.atcLaneChangeSpeedMin = 20 / 3.6
    self.assertEqual(self.run_frames(dh, 3, cs=carstate(25), cm=cm)[-1], LCS.preLaneChange)
    dh = self.helper()
    dh.laneChangeSpeedMin = 20 / 3.6  # the driver's does not open it for the auto turn control
    self.assertEqual(self.run_frames(dh, 3, cs=carstate(25), cm=cm)[-1], LCS.off)

  def test_driver_lane_change_speed(self):
    dh = self.helper()
    dh.laneChangeSpeedMin = 20 / 3.6
    self.run_frames(dh, 30, cs=carstate(25))  # the lane seen for a while (below 30 km/h a new lane reads as a turn)
    with open(self.lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": -1}, f)
    seen = [s for _ in range(40) for s in self.run_frames(dh, 1, cs=carstate(25))]
    self.assertIn(LCS.preLaneChange, seen)
    # the remote keeps the driver's speed, not the auto turn control's
    dh = self.helper()
    dh.atcLaneChangeSpeedMin = 20 / 3.6
    self.run_frames(dh, 30, cs=carstate(25))
    with open(self.lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": -1}, f)
    seen = [s for _ in range(40) for s in self.run_frames(dh, 1, cs=carstate(25))]
    self.assertNotIn(LCS.preLaneChange, seen)

  def test_atc_left_waits_for_the_driver(self):
    # the reference's left ATC lane change is manual only; with no lamp in pre there is no echo to start it
    dh = self.helper()
    states = self.run_frames(dh, 200, cm=carrot_man("atc left", 150, 3))
    self.assertEqual(states[-1], LCS.preLaneChange)
    self.assertEqual(atc_lamp(dh), (0, 0))

  def test_driver_blinker_against_atc_cancels_lamp(self):
    dh = self.helper()
    cs = carstate()
    cs.leftBlinker = True
    self.run_frames(dh, 3, cs=cs, cm=carrot_man("fork right", 150, 4))
    self.assertEqual(dh.atc_active, 2)
    msg = log.Event.new_message().init("s20Noo")
    fill_blinker_bridge(msg, dh)
    self.assertFalse(msg.active)
    self.assertTrue(msg.nooDriverCancel)
    self.assertEqual((msg.nooTurnDirection, msg.nooLaneChangeDirection), (0, 0))

  def test_no_atc_no_lamp(self):
    dh = self.helper()
    self.run_frames(dh, 3)
    msg = log.Event.new_message().init("s20Noo")
    fill_blinker_bridge(msg, dh)
    self.assertFalse(msg.active)
    self.assertEqual((msg.nooTurnDirection, msg.nooLaneChangeDirection), (0, 0))

  def test_bcan_blinker_reads_master_messages(self):
    try:
      import cereal.messaging  # noqa: F401  (bcan_blinker needs msgq built)
    except ImportError:
      raise unittest.SkipTest("needs msgq built") from None
    from s20.glb.bcan_blinker import _Plan, CHANGING
    from s20.glb.bcan_blinker_core import lane_direction
    mv2 = log.Event.new_message().init("modelV2")
    mv2.meta.laneChangeState = LCS.laneChangeStarting
    mv2.meta.laneChangeDirection = log.LaneChangeDirection.left
    noo = log.Event.new_message().init("s20Noo")
    noo.nooLaneChangeDirection = -1
    sm = {"modelV2": mv2.as_reader(), "s20Noo": noo.as_reader()}

    class SM(dict):
      alive = {"s20Noo": True}
    plan = _Plan(SM(sm))
    self.assertIn(plan.laneChangeState, CHANGING)
    self.assertEqual(str(plan.laneChangeState), "laneChangeStarting")
    self.assertEqual(lane_direction(plan.laneChangeDirection), "L")
    self.assertEqual(plan.nooLaneChangeDirection, -1)


if __name__ == "__main__":
  unittest.main()
