"""Phone ROM wiring of g_blinker's lane change stack, with the real modules (no stubs): modeld's switch
(S20DesireHelper: g_blinker's DesireHelper while NavigationOnOpenpilot or BtRemoteEnabled is on) on the ROM's modelV2 / carState and a
remote lane request file, s20Noo, and bcan_blinker's view of the ROM's messages."""
import json, os, tempfile, time, unittest

from cereal import log
from opendbc.car.structs import car

from s20.navi import params_extra
from s20.glb import hud_remote
from s20.glb.modeld_hook import S20DesireHelper
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper as MasterDesireHelper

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
  m.meta.desireState = [0.0] * 8
  return m


def carstate(kph=80.0):
  cs = car.CarState.new_message()
  cs.vEgo = kph / 3.6
  cs.gearShifter = car.CarState.GearShifter.drive
  return cs


class TestS20Wiring(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    params_extra._dir = self.tmp.name

  def tearDown(self):
    params_extra._dir = None
    self.tmp.cleanup()

  def _dh(self, **settings):
    for k, v in settings.items():
      params_extra.put_int(k, v)
    dh = S20DesireHelper(MasterDesireHelper)
    return dh

  def test_master_helper_while_all_off(self):
    dh = self._dh()
    dh.update(carstate(), True, 0.0, model())
    self.assertFalse(dh.use_glb)
    self.assertIs(dh.active, dh.stock)
    msg = log.Event.new_message().init("s20Noo")
    dh.fill_noo(msg)
    self.assertFalse(msg.active)

  def test_remote_lane_change_left(self):
    dh = self._dh(LaneChangeEnabled=1, BtRemoteEnabled=1, RemoteLaneChangeDelay=10)
    dh.update(carstate(), True, 0.0, model())
    self.assertTrue(dh.use_glb)
    lane_file = os.path.join(self.tmp.name, "lane.json")
    dh.glb.remote_lane.lane_file = lane_file
    # bt_remote's lane press (hud_remote journal), fresh for 0.3 s
    with open(lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": -1}, f)
    states = []
    for _ in range(40):  # 2 s of model frames
      dh.update(carstate(), True, 0.0, model())
      states.append(dh.lane_change_state)
    self.assertEqual(states[0], LCS.preLaneChange)  # signal first (the ESP32 blinker taps now)
    i = states.index(LCS.laneChangeStarting)
    self.assertGreaterEqual(i, 18)  # after RemoteLaneChangeDelay (1.0 s)
    self.assertEqual(dh.desire, D.laneChangeLeft)
    self.assertEqual(dh.lane_change_direction, log.LaneChangeDirection.left)
    msg = log.Event.new_message().init("s20Noo")
    dh.fill_noo(msg)
    self.assertTrue(msg.active)
    self.assertEqual(msg.remoteDirection, -1)

  def test_brake_cancels_remote_request(self):
    dh = self._dh(LaneChangeEnabled=1, BtRemoteEnabled=1)
    dh.update(carstate(), True, 0.0, model())
    lane_file = os.path.join(self.tmp.name, "lane.json")
    dh.glb.remote_lane.lane_file = lane_file
    with open(lane_file, "w") as f:
      json.dump({"ts": time.monotonic(), "direction": 1}, f)
    dh.update(carstate(), True, 0.0, model())
    self.assertEqual(dh.lane_change_state, LCS.preLaneChange)
    cs = carstate()
    cs.brakePressed = True
    dh.update(cs, True, 0.0, model())
    dh.update(carstate(), True, 0.0, model())
    self.assertEqual(dh.lane_change_state, LCS.off)

  def test_lever_needs_lane_change_enabled(self):
    dh = self._dh(NavigationOnOpenpilot=1, LaneChangeEnabled=0)
    cs = carstate()
    cs.leftBlinker = True
    dh.update(cs, True, 0.0, model())
    self.assertTrue(dh.use_glb)
    self.assertEqual(dh.lane_change_state, LCS.off)  # g_blinker: lane change assist off -> no lever lane change

  def test_overtake_slow_lead_on_highway(self):
    dh = self._dh(NavigationOnOpenpilot=1, LaneChangeEnabled=1, S20OvertakeSpeed=20, S20OvertakeStart=1)
    guide = os.path.join(self.tmp.name, "guide.json")
    now_ms = time.time() * 1000  # noqa: TID251  (the navi stream's wall clock)
    with open(guide, "w") as f:
      json.dump({"updated_at_ms": now_ms, "stream_updated_at_ms": {"speed": now_ms},
                 "speed": {"road_limit_kph": 100}}, f)
    radar = log.Event.new_message().init("radarState")
    radar.leadOne.status, radar.leadOne.radar = True, True
    radar.leadOne.dRel, radar.leadOne.vLead = 50.0, 70 / 3.6
    cs = carstate(75)
    cs.vCruise = 100.0
    road = model(edge=5.6)  # three lanes, in the middle one
    dh.update(cs, True, 0.0, road, radar)
    dh.glb.navigation_route.state_file = guide
    dh.glb.navigation_route.last_read = float("-inf")  # read the guide now (it is read 5 times a second)
    states = []
    for _ in range(100):
      dh.update(cs, True, 0.0, road, radar)
      states.append(dh.lane_change_state)
    msg = log.Event.new_message().init("s20Noo")
    dh.fill_noo(msg)
    self.assertEqual(states[25], LCS.off)                  # the lead has to stay slow for 1.5 s
    i = states.index(LCS.preLaneChange)
    j = states.index(LCS.laneChangeStarting)
    self.assertGreaterEqual(j - i, 59)                      # signals 3 s first
    self.assertEqual(dh.lane_change_direction, log.LaneChangeDirection.left)
    self.assertEqual(msg.nooLaneChangeDirection, -1)       # the ESP32 blinker follows it
    self.assertEqual((msg.overtakeState, msg.overtakeReason), (2, "changing"))
    radar.leadOne.vLead = 95 / 3.6
    for _ in range(40):
      dh.update(cs, True, 0.0, road, radar)
    self.assertEqual(dh.lane_change_state, LCS.off)
    dh.fill_noo(msg)
    self.assertEqual((msg.overtakeState, msg.overtakeReason), (3, "passing"))

  def test_bcan_blinker_reads_master_messages(self):
    try:
      import openpilot.cereal.messaging  # noqa: F401  (bcan_blinker needs msgq built)
    except ImportError:
      raise unittest.SkipTest("needs msgq built") from None
    from s20.glb.bcan_blinker import _Plan, CHANGING
    from s20.glb.bcan_blinker_core import lane_direction
    mv2 = log.Event.new_message().init("modelV2")
    mv2.meta.laneChangeState = LCS.preLaneChange
    mv2.meta.laneChangeDirection = log.LaneChangeDirection.left
    noo = log.Event.new_message().init("s20Noo")
    noo.nooLaneChangeDirection = -1
    sm = {"modelV2": mv2.as_reader(), "s20Noo": noo.as_reader()}

    class SM(dict):
      alive = {"s20Noo": True}
    plan = _Plan(SM(sm))
    self.assertIn(plan.laneChangeState, CHANGING)
    self.assertEqual(str(plan.laneChangeState), "preLaneChange")
    self.assertEqual(lane_direction(plan.laneChangeDirection), "L")
    self.assertEqual(plan.nooLaneChangeDirection, -1)


if __name__ == "__main__":
  unittest.main()
