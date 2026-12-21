import math

from opendbc.can import CANParser
from opendbc.car import Bus, structs
from opendbc.car.interfaces import RadarInterfaceBase
from opendbc.car.hyundai.values import DBC
from opendbc_repo.opendbc.car.hyundai.values import HyundaiFlags
from openpilot.selfdrive.controls.neokii.cruise_state_manager import is_radar_disabler

SCC_TID = 0
RADAR_START_ADDR = 0x500
RADAR_MSG_COUNT = 32
RADAR_TRACK_ID_OFFSET = 32

# POC for parsing corner radars: https://github.com/commaai/openpilot/pull/24221/


def get_radar_can_parser(CP):
  if Bus.radar not in DBC[CP.carFingerprint]:
    return None
  messages = [(f"RADAR_TRACK_{addr:x}", 50) for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT)]
  return CANParser(DBC[CP.carFingerprint][Bus.radar], messages, 1)


def get_radar_can_parser_scc(CP):
  # SCC11 is read on the bus the SCC module sits on for this car.
  return CANParser(DBC[CP.carFingerprint][Bus.pt], [("SCC11", 50)], CP.sccBus)


class RadarInterface(RadarInterfaceBase):
  def __init__(self, CP):
    super().__init__(CP)
    # Raw radar tracks only when the stock SCC is disabled (or on CAN FD); otherwise the SCC11 point.
    self.radar_tracks = bool(CP.flags & HyundaiFlags.CANFD) or is_radar_disabler(CP)
    self.rcp_tracks = get_radar_can_parser(CP) if self.radar_tracks else None
    self.rcp_scc = None if self.radar_tracks else get_radar_can_parser_scc(CP)
    self.trigger_msg_tracks = RADAR_START_ADDR + RADAR_MSG_COUNT - 1
    self.updated_tracks = set()
    self.updated_scc = set()

    self.radar_off_can = CP.radarUnavailable

    self.vRel_last = 0
    self.dRel_last = 0

    if self.rcp_tracks is not None:
      for i in range(RADAR_MSG_COUNT):
        t_id = i + RADAR_TRACK_ID_OFFSET
        self.pts[t_id] = structs.RadarData.RadarPoint()
        self.pts[t_id].measured = False
        self.pts[t_id].trackId = t_id
        self.pts[t_id].radarSource = "frontRadar"

    if self.rcp_scc is not None:
      self.pts[SCC_TID] = structs.RadarData.RadarPoint()
      self.pts[SCC_TID].trackId = SCC_TID
      self.pts[SCC_TID].radarSource = "scc"

    self.frame = 0

  def update(self, can_strings):
    self.frame += 1
    if self.radar_off_can or (self.rcp_tracks is None and self.rcp_scc is None):
      return super().update(None)

    if self.rcp_scc is not None:
      vls_s = self.rcp_scc.update(can_strings)
      self.updated_scc.update(vls_s)

    track_ready = False
    if self.rcp_tracks is not None:
      vls_t = self.rcp_tracks.update(can_strings)
      self.updated_tracks.update(vls_t)
      track_ready = self.trigger_msg_tracks in self.updated_tracks

    scc_ready = self.frame % 5 == 0 and self.rcp_scc is not None

    if track_ready:
      self._update(self.updated_tracks)
      self.updated_tracks.clear()

    if not (track_ready or scc_ready):
      return None

    if self.rcp_scc is not None:
      self._update_scc(self.updated_scc)
    self.updated_scc.clear()

    ret = structs.RadarData()
    if ((self.rcp_tracks is not None and not self.rcp_tracks.can_valid) or
        (self.rcp_scc is not None and not self.rcp_scc.can_valid)):
      ret.errors.canError = True
    ret.points = [point for point in self.pts.values() if point.measured]
    return ret

  def _update(self, updated_messages):
    for i in range(RADAR_MSG_COUNT):
      addr = RADAR_START_ADDR + i
      t_id = i + RADAR_TRACK_ID_OFFSET
      msg = self.rcp_tracks.vl[f"RADAR_TRACK_{addr:x}"]
      valid = msg['STATE'] in (3, 4)
      if valid:
        azimuth = math.radians(msg['AZIMUTH'])
        self.pts[t_id].measured = True
        self.pts[t_id].dRel = math.cos(azimuth) * msg['LONG_DIST']
        self.pts[t_id].yRel = 0.5 * -math.sin(azimuth) * msg['LONG_DIST']
        self.pts[t_id].vRel = msg['REL_SPEED']
        self.pts[t_id].vLead = self.pts[t_id].vRel + self.v_ego
        self.pts[t_id].aRel = float('nan')
        self.pts[t_id].yvRel = 0
      else:
        self._clear_point(t_id)

  def _clear_point(self, t_id):
    self.pts[t_id].measured = False
    self.pts[t_id].dRel = 0
    self.pts[t_id].yRel = 0
    self.pts[t_id].vRel = 0
    self.pts[t_id].vLead = self.v_ego
    self.pts[t_id].aRel = float('nan')
    self.pts[t_id].yvRel = 0

  def _update_scc(self, updated_messages):
    cpt = self.rcp_scc.vl
    t_id = SCC_TID
    dRel = cpt["SCC11"]['ACC_ObjDist']
    vRel = cpt["SCC11"]['ACC_ObjRelSpd']
    new_pts = abs(dRel - self.dRel_last) > 3 or abs(vRel - self.vRel_last) > 1
    vLead = vRel + self.v_ego
    valid = cpt["SCC11"]['ACC_ObjStatus'] and dRel < 150 and not new_pts
    self.pts[t_id].measured = bool(valid)
    if not valid:
      self.pts[t_id].dRel = 0
      self.pts[t_id].yRel = 0
      self.pts[t_id].vRel = 0
      self.pts[t_id].vLead = self.pts[t_id].vRel + self.v_ego
      self.pts[t_id].aRel = float('nan')
      self.pts[t_id].yvRel = 0
    else:
      self.pts[t_id].dRel = dRel
      self.pts[t_id].yRel = -cpt["SCC11"]['ACC_ObjLatPos']  # in car frame's y axis, left is negative
      self.pts[t_id].vRel = vRel
      self.pts[t_id].vLead = vLead
      self.pts[t_id].aRel = float('nan')
      self.pts[t_id].yvRel = 0

    self.dRel_last = dRel
    self.vRel_last = vRel
