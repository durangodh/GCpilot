from opendbc.car.crc import CRC8J1850, mk_crc8_fun

from openpilot.selfdrive.controls.neokii.cruise_state_manager import CruiseStateManager
from openpilot.selfdrive.controls.neokii.navi_controller import SpeedLimiter

hyundai_checksum = mk_crc8_fun(CRC8J1850, init_crc=0xFD, xor_out=0xDF)

class StockStop:
  """The last of a stop as the stock SCC of the Genesis DH sends it (its SCC12 on the radar's bus, recorded): the brake
  request goes on without StopReq down to ~0.3 m/s, then StopReq comes on and the request is 0 from that same frame, so
  the car's own brake system finishes the stop and holds it.

  A car that does not stop that way (moving again, or still rolling after ROLL_TIME) gets the brake request back."""
  STOP_REQ_V_EGO = 0.3  # m/s, the stock StopReq came on at 0.27-0.29
  ROLL_V_EGO = 0.1      # m/s, still rolling
  ROLL_TIME = 2.0       # s
  MOVING_V_EGO = 0.5    # m/s

  def __init__(self, dt=0.02):  # SCC12 goes out at 50 Hz
    self.dt = dt
    self.reset()

  def reset(self):
    self.requested = False
    self.brake_again = False
    self.roll_t = 0.0

  def update(self, stopping, v_ego, accel):
    """returns StopReq and the accel request"""
    if not stopping:
      self.reset()
      return 0, accel

    self.requested = self.requested or v_ego <= self.STOP_REQ_V_EGO
    if not self.requested:
      return 0, accel

    self.roll_t = self.roll_t + self.dt if v_ego > self.ROLL_V_EGO else 0.0
    self.brake_again = self.brake_again or v_ego > self.MOVING_V_EGO or self.roll_t > self.ROLL_TIME
    return 1, accel if self.brake_again else 0.0


def create_mdps12(packer, frame, mdps12):
  values = mdps12
  values["CF_Mdps_ToiActive"] = 0
  values["CF_Mdps_ToiUnavail"] = 1
  values["CF_Mdps_MsgCount2"] = frame % 0x100
  values["CF_Mdps_Chksum2"] = 0

  dat = packer.make_can_msg("MDPS12", 2, values)[1]
  checksum = sum(dat) % 256
  values["CF_Mdps_Chksum2"] = checksum

  return packer.make_can_msg("MDPS12", 2, values)

def create_acc_commands(packer, enabled, accel, upper_jerk, idx, hud_control,
                        set_speed, stopping, long_override, CS, stock_cam, stock_stop=None):
  commands = []

  cruise_enabled = enabled and CS.out.cruiseState.enabled

  values = CS.scc11
  values["MainMode_ACC"] = CS.out.cruiseState.available
  values["TauGapSet"] = hud_control.leadDistanceBars or CS.out.cruiseState.leadDistanceBars  # GC pilot: the cluster's gap
  values["VSetDis"] = set_speed if cruise_enabled else 0
  values["AliveCounterACC"] = idx % 0x10
  values["ObjValid"] = hud_control.leadVisible

  if CruiseStateManager.instance().cruise_state_control:
    values["DriverAlertDisplay"] = 0

  #values["ACC_ObjStatus"] = 1,  # close lead makes controls tighter
  #values["ACC_ObjLatPos"] = 0,
  #values["ACC_ObjRelSpd"] = 10,
  #values["ACC_ObjDist"] = 50,  # close lead makes controls tighter

  if not stock_cam:
    active_cam = SpeedLimiter.instance().get_cam_active()
    values["Navi_SCC_Camera_Act"] = 2 if active_cam else 0
    values["Navi_SCC_Camera_Status"] = 2 if active_cam else 0

  commands.append(packer.make_can_msg("SCC11", 0, values))

  stop_req = 1 if stopping else 0
  if stock_stop is not None:
    stop_req, accel = stock_stop.update(cruise_enabled and stopping, CS.out.vEgo, accel)

  values = CS.scc12
  values["ACCMode"] = 2 if cruise_enabled and long_override else 1 if cruise_enabled else 0
  values["StopReq"] = stop_req if cruise_enabled else 0
  values["aReqRaw"] = accel
  values["aReqValue"] = accel
  values["CR_VSM_Alive"] = idx % 0xF
  values["CR_VSM_ChkSum"] = 0
  scc12_dat = packer.make_can_msg("SCC12", 0, values)[1]
  values["CR_VSM_ChkSum"] = 0x10 - sum(sum(divmod(i, 16)) for i in scc12_dat) % 0x10

  commands.append(packer.make_can_msg("SCC12", 0, values))

  if CS.scc14 is not None:
    values = CS.scc14

    if enabled:
      if cruise_enabled:
        values["ACCMode"] = 2 if CS.out.gasPressed and (accel > -0.2) else 1
      if stopping:
        values["JerkUpperLimit"] = 0.5
        values["JerkLowerLimit"] = 10.
        values["ComfortBandUpper"] = 0.
        values["ComfortBandLower"] = 0.
        if CS.out.vEgo > 0.27:
          values["ComfortBandUpper"] = 2.
          values["ComfortBandLower"] = 0.
      else:
        values["JerkUpperLimit"] = 50.
        values["JerkLowerLimit"] = 50.
        values["ComfortBandUpper"] = 50.
        values["ComfortBandLower"] = 50.

    commands.append(packer.make_can_msg("SCC14", 0, values))

  return commands

def create_acc_opt(packer, CS):
  return packer.make_can_msg("SCC13", 0, CS.scc13)

