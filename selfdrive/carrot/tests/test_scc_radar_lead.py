"""the stock SCC's radar target (SCC11) all the way to radarState: car CAN -> RadarInterface as card calls it -> radard.
The two halves have to fit: a point radard does not take as measured leaves only the camera's distance."""
import inspect
import math
from types import SimpleNamespace

import pytest

from cereal import car, log
from opendbc.can.packer import CANPacker
from opendbc.car.hyundai.radar_interface import RadarInterface
from opendbc.car.hyundai.values import CAR, DBC
from openpilot.selfdrive.car import card
from openpilot.selfdrive.carrot.radar.radard_dpath import DPathRadarD

V_EGO = 16.0


def model(distance):
  m = log.ModelDataV2.new_message()
  t = [10.0 * (i / 32) ** 2 for i in range(33)]
  m.position.t, m.position.x, m.position.y = t, [V_EGO * x for x in t], [0.0] * 33
  leads = m.init('leadsV3', 3)
  for i, lead in enumerate(leads):
    lead.prob = 1.0 if i == 0 else 0.0
    lead.x, lead.y, lead.v, lead.a = [distance + 1.52] * 6, [0.0] * 6, [V_EGO] * 6, [0.0] * 6
    lead.xStd, lead.yStd, lead.vStd, lead.aStd = [2.0] * 6, [0.5] * 6, [1.0] * 6, [0.5] * 6
  return m


@pytest.mark.parametrize('camera', [21.0, 29.0])
def test_the_radar_distance_is_used(camera):
  CP = car.CarParams.new_message(brand='hyundai', carFingerprint=CAR.HYUNDAI_GENESIS, sccBus=2)
  packer = CANPacker(DBC[CAR.HYUNDAI_GENESIS]['pt'])
  radar, radard, state = RadarInterface(CP), DPathRadarD(CP), None
  points = []
  for i in range(900):
    t = i * 0.01
    frames = []
    if i % 2 == 0:
      frames = [packer.make_can_msg('SCC11', 2, {'ACC_ObjStatus': 1, 'ObjValid': 1, 'ACC_ObjDist': 20.0, 'ACC_ObjRelSpd': 0.0,
                                                 'ACC_ObjLatPos': 0.0, 'AliveCounterACC': i // 2 % 16})]
    rd = radar.update_carrot(V_EGO, 0.0, t, [(int(t * 1e9), frames)])
    if rd is not None:
      points = list(rd.points)
    if i % 5 == 0:
      times = dict.fromkeys(('modelV2', 'carState', 'liveTracks'), int((t + 1) * 1e9))
      sm = type('SM', (dict,), {'logMonoTime': times, 'all_checks': lambda self: True})(
        modelV2=model(camera), carState=SimpleNamespace(vEgo=V_EGO), livePose=log.LivePose.new_message())
      radard.update(sm, SimpleNamespace(points=points, errors=car.RadarData.new_message().errors))
      state = radard.radar_state.leadOne
  assert points and points[0].measured and math.isclose(points[0].dRel, 20.0, abs_tol=0.1)
  assert state.status and state.radar
  assert state.dRel == pytest.approx(20.0, abs=0.5)
  assert state.vLeadK == pytest.approx(V_EGO, abs=0.3)


def test_card_updates_the_radar_with_the_lead_dynamics():
  # update_carrot() gives the points the car's speed and the lead's accel; plain update() does not
  assert 'self.RI.update_carrot(' in inspect.getsource(card.Car.state_update)
