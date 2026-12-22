"""the last of a stop as the Genesis DH's stock SCC sends it (hyundaican_community.StockStop), through the car controller's
message builder"""
from types import SimpleNamespace as NS

import pytest
from opendbc.can import CANPacker, CANParser
from opendbc.car import gen_empty_fingerprint
from opendbc.car.hyundai.carcontroller import CarController
from opendbc.car.hyundai.hyundaican_community import StockStop, create_acc_commands
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.values import CAR, DBC

DT = 0.02


def sent(v_ego, stopping, accel, stock_stop, enabled=True):
  """StopReq, aReqRaw and aReqValue on the bus"""
  names = [("SCC11", 0), ("SCC12", 0)]
  parser = CANParser("hyundai_kia_generic", names, 0)
  cs = NS(scc11=dict(parser.vl["SCC11"]), scc12=dict(parser.vl["SCC12"]), scc14=None,
          out=NS(vEgo=v_ego, gasPressed=False, cruiseState=NS(enabled=enabled, available=True, leadDistanceBars=2)))
  hud = NS(leadDistanceBars=2, leadVisible=True)
  msgs = create_acc_commands(CANPacker("hyundai_kia_generic"), enabled, accel, 1., 0, hud, 50, stopping, False, cs, True, stock_stop)
  parser.update([(1, msgs)])
  scc12 = parser.vl["SCC12"]
  return scc12["StopReq"], round(scc12["aReqRaw"], 2), round(scc12["aReqValue"], 2)


def test_the_request_is_zero_from_the_first_stopreq_frame():
  stop = StockStop()
  assert sent(.45, True, -.5, stop) == (0, -.5, -.5)  # still rolling: the brake, no StopReq
  assert sent(.31, True, -.5, stop) == (0, -.5, -.5)
  assert sent(.29, True, -.5, stop) == (1, 0., 0.)
  for v in (.2, .1, .03, 0., 0.):
    assert sent(v, True, -.5, stop) == (1, 0., 0.)


def test_standing_still_holds_as_long_as_it_takes():
  stop = StockStop()
  for _ in range(int(60 / DT)):
    assert stop.update(True, 0., -.5) == (1, 0.)


def test_a_car_that_rolls_on_is_braked_again():
  stop = StockStop()
  out = [stop.update(True, .2, -.5) for _ in range(int(3 / DT))]
  assert out[int(1.9 / DT)] == (1, 0.) and out[int(2.1 / DT)] == (1, -.5) and out[-1] == (1, -.5)
  assert stop.update(True, 0., -.5) == (1, -.5)  # and it stays


def test_a_car_that_speeds_up_is_braked_again_at_once():
  stop = StockStop()
  assert stop.update(True, .25, -.5) == (1, 0.)
  assert stop.update(True, .55, -.5) == (1, -.5)


def test_the_start_clears_it():
  stop = StockStop()
  stop.update(True, 0., -.5)
  assert stop.update(False, 0., 1.) == (0, 1.)
  assert stop.update(True, .45, -.5) == (0, -.5)


def test_other_cars_and_disengaged_are_as_before():
  assert sent(.45, True, -.5, None) == (1, -.5, -.5)
  assert sent(.1, True, -.5, None) == (1, -.5, -.5)
  assert sent(.1, True, 0., StockStop(), enabled=False) == (0, 0., 0.)


@pytest.mark.parametrize("car, on", [(CAR.HYUNDAI_GENESIS, True), (CAR.GENESIS_G80, False), (CAR.HYUNDAI_SONATA, False)])
def test_only_on_the_recorded_car(car, on):
  CP = CarInterface.get_params(car, gen_empty_fingerprint(), [], True, False, False)
  assert (CarController(DBC[car], CP).stock_stop is not None) == on
