# the lateral controllers' saturation (openpilot's test_latcontrol.py, the phone ROM's controller API) and the
# Genesis DH's lateral setup as the phone ROM's
import pytest

from cereal import car, log
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.hyundai.values import CAR as HYUNDAI, CarControllerParams
from opendbc.car.nissan.values import CAR as NISSAN
from opendbc.car.toyota.values import CAR as TOYOTA
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.latcontrol_angle import LatControlAngle
from openpilot.selfdrive.controls.lib.latcontrol_pid import LatControlPID
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque


@pytest.mark.parametrize("car_name, controller", [(HONDA.HONDA_CIVIC, LatControlPID), (TOYOTA.TOYOTA_RAV4, LatControlTorque),
                                                  (NISSAN.NISSAN_LEAF, LatControlAngle),
                                                  (HYUNDAI.HYUNDAI_GENESIS, LatControlTorque)])
def test_saturation(car_name, controller):
  CarInterface = interfaces[car_name]
  CP = CarInterface.get_non_essential_params(car_name)
  CI = CarInterface(CP)
  VM = VehicleModel(CP)

  controller = controller(CP.as_reader(), CI, DT_CTRL)

  CS = car.CarState.new_message()
  CS.vEgo = 30
  CS.steeringPressed = False
  params = log.LiveParametersData.new_message()

  # Saturate for curvature limited and controller limited
  for _ in range(1000):
    _, _, lac_log = controller.update(True, CS, VM, params, False, 0, True, 0.2)
  assert lac_log.saturated

  for _ in range(1000):
    _, _, lac_log = controller.update(True, CS, VM, params, False, 0, False, 0.2)
  assert not lac_log.saturated

  for _ in range(1000):
    _, _, lac_log = controller.update(True, CS, VM, params, False, 1, False, 0.2)
  assert lac_log.saturated


def test_genesis_lateral_setup_as_the_phone_rom():
  CP = interfaces[HYUNDAI.HYUNDAI_GENESIS].get_non_essential_params(HYUNDAI.HYUNDAI_GENESIS)
  assert CP.steerActuatorDelay == pytest.approx(0.2)
  assert CP.steerLimitTimer == pytest.approx(2.0)
  assert CP.centerToFront == pytest.approx(CP.wheelbase * 0.5)  # CarSpecs default, kept as the phone ROM
  assert CP.minSteerSpeed == 0.  # smart MDPS: steers at any speed
  limits = CarControllerParams(CP)
  assert (limits.STEER_MAX, limits.STEER_DELTA_UP, limits.STEER_DELTA_DOWN) == (409, 4, 7)  # GC: the panda's limits


def test_genesis_torque_log_has_the_values_in_use():
  """the driving screen's LT(lat accel factor / friction): the car's values, then torqued's learned ones"""
  car_name = HYUNDAI.HYUNDAI_GENESIS
  CarInterface = interfaces[car_name]
  CP = CarInterface.get_non_essential_params(car_name)
  controller = LatControlTorque(CP.as_reader(), CarInterface(CP), DT_CTRL)
  VM = VehicleModel(CP)
  CS = car.CarState.new_message()
  CS.vEgo = 20
  params = log.LiveParametersData.new_message()
  controller.use_live_torque = True
  controller.update_live_torque_params(2.5, 0.0, 0.12)
  _, _, lac_log = controller.update(False, CS, VM, params, False, 0, False, 0.2)
  assert (lac_log.latAccelFactor, lac_log.friction) == (pytest.approx(2.5), pytest.approx(0.12))
