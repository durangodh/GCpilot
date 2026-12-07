"""
The Genesis DH's cluster information for the Remote HUD app, read from the car's CAN (panda bus 0, C-CAN; SCC12 from
the radar on bus 2) the way g_blinker's DH carstate filled its extra carState fields (selfdrive/car/hyundai/carstate.py):
doors / trunk / hood, windows, seat belts, lamps, wipers, warning lamps, fuel, range, odometer, outside temperature,
engine rpm / oil / coolant, gear step, parking sensors, AEB / blind spot system faults. Master's carState has none of
them, so this runs in the HUD link process (only while S20Hud is on), not in card. Every message is optional: one that
never comes shows as the app's "unknown" (-1 / -1000 / null), as in g_blinker.
"""
from opendbc.can.parser import CANParser

DBC = "hyundai_kia_generic"  # the ROM's name for the Hyundai CAN DBC
BUS_PT, BUS_SCC = 0, 2
NAN = float("nan")  # CANParser: frequency NaN = no alive check (all of these are optional)
PT_MSGS = ("CGW1", "CGW2", "CGW4", "CLU12", "CLU13", "ACU11", "DATC11", "TCS13", "TCS15", "EMS12", "EMS14", "EMS19",
           "EMS_366", "EMS11", "LVR11", "PAS11", "LCA11", "GW_IPM_PE_1")
PAS_HOLD_NS = 1_000_000_000  # PAS11 is slower than the car: its last sample holds 1 s, then "no sensors"
BELT_INDICATORS = ("CF_Gway_AstSeatBeltInd", "CF_Gway_RCSeatBeltInd", "CF_Gway_RLSeatBeltInd", "CF_Gway_RRSeatBeltInd")


def wiper_mode(cgw1) -> int:
  """g_blinker: 0 off, 1 auto, 2 intermittent, 3 low, 4 high, 5 mist"""
  if cgw1["CF_Gway_WiperHighSw"]:
    return 4
  if cgw1["CF_Gway_WiperLowSw"]:
    return 3
  if cgw1["CF_Gway_WiperAutoSw"]:
    return 1
  if cgw1["CF_Gway_WiperIntSw"]:
    return 2
  if cgw1["CF_Gway_WiperMistSw"]:
    return 5
  return 0


class ClusterCan:
  def __init__(self, sock=None):
    self.pt = CANParser(DBC, [(m, NAN) for m in PT_MSGS], BUS_PT)
    self.scc = CANParser(DBC, [("SCC12", NAN)], BUS_SCC)
    self.sock = sock
    self.seen: set[str] = set()
    self.pas_t = None
    self.last_t = 0
    self.outside_temp = None

  def open(self):
    if self.sock is None:
      from cereal import messaging
      self.sock = messaging.sub_sock("can", conflate=False, timeout=0)

  def poll(self):
    """read the CAN received since the last call"""
    from cereal import messaging
    from openpilot.selfdrive.pandad import can_capnp_to_list
    self.open()
    strings = messaging.drain_sock_raw(self.sock)
    if strings:
      self.update(can_capnp_to_list(strings))

  def update(self, can_list):
    """can_list: [(nanos, [(address, data, bus), ...]), ...]"""
    updated = self.pt.update(can_list) | self.scc.update(can_list)
    for addr in updated:
      name = self.pt.dbc.addr_to_msg[addr].name if addr in self.pt.dbc.addr_to_msg else str(addr)
      self.seen.add(name)
    if can_list:
      self.last_t = can_list[-1][0]
    if self.pt.vl_all["PAS11"]["CF_Gway_PASSystemOn"]:  # a PAS11 frame came (g_blinker: its arrival, any value)
      self.pas_t = self.last_t
    temps = self.pt.vl_all["DATC11"]["CR_Datc_OutTempC"]  # the DH cluster shows DATC11's (g_blinker)
    if temps and -39.5 < temps[-1] <= 80.:
      self.outside_temp = round(float(temps[-1]), 1)

  def fields(self) -> dict:
    """the Remote HUD packet's cluster fields (g_blinker remote_hud.py names and unknown values)"""
    v, seen = self.pt.vl, self.seen
    cgw1, cgw2, cgw4 = v["CGW1"], v["CGW2"], v["CGW4"]
    out: dict = {}
    if "CGW1" in seen:
      out["doors"] = {"fl": bool(cgw1["CF_Gway_DrvDrSw"]), "fr": bool(cgw1["CF_Gway_AstDrSw"]),
                      "rl": bool(cgw2["CF_Gway_RLDrSw"]), "rr": bool(cgw2["CF_Gway_RRDrSw"]),
                      "trunk": bool(cgw1["CF_Gway_TrunkTgSw"]), "hood": bool(cgw1["CF_Gway_HoodSw"])}
      out["lowBeam"] = any((bool(cgw1["CF_Gway_HeadLampLow"]), bool(cgw2["CF_Gway_AvTail"]),
                            bool(cgw2["CF_Gway_ExtTailAct"]), bool(cgw2["CF_Gway_IntTailAct"]),
                            int(v["GW_IPM_PE_1"]["C_TailLampActivity"]) != 0))
      out["highBeam"] = bool(cgw1["CF_Gway_HeadLampHigh"])
      out["frontFog"] = bool(cgw1["CF_Gway_Frt_Fog_Act"])
      out["wiperMode"] = wiper_mode(cgw1)
      out["seatbeltUnlatched"] = (cgw1["CF_Gway_DrvSeatBeltSw"] == 0 or
                                  ("CGW4" in seen and any(int(cgw4[s]) != 0 for s in BELT_INDICATORS)))
    if "CGW4" in seen:
      out["windows"] = {"fl": bool(cgw4["CF_Gway_DrvWdwStat"]), "fr": bool(cgw4["CF_Gway_AstWdwStat"]),
                        "rl": bool(cgw4["CF_Gway_RLWdwState"]), "rr": bool(cgw4["CF_Gway_RRWdwState"])}
    if "TCS13" in seen:
      out["parkingBrake"] = v["TCS13"]["PBRAKE_ACT"] == 1
      out["brakeLights"] = bool(v["TCS13"]["BrakeLight"] or v["TCS13"]["DriverBraking"])
    if "TCS15" in seen:
      out["absWarning"] = bool(v["TCS15"]["ABS_W_LAMP"])
    if "ACU11" in seen:
      out["airbagWarning"] = int(v["ACU11"]["CF_Acu_FltStat"]) != 0
    if "EMS14" in seen:
      out["engineWarning"] = bool(v["EMS14"]["L_MIL"])
    if "EMS19" in seen:
      out["batteryWarning"] = bool(v["EMS19"]["BAT_LAMP_STAT"])
      out["oilPressureWarning"] = bool(v["EMS19"]["CF_Ems_OPSFail"])
    if "CLU13" in seen:
      out["lowFuelWarning"] = int(v["CLU13"]["CF_Clu_LowfuelWarn"]) != 0
      out["distanceToEmpty"] = round(float(v["CLU13"]["CF_Clu_DTE"]), 1)
      out["fuelLevel"] = round(float(v["CLU13"]["CF_Clu_FuelDispLvl"]), 1)  # raw 0..31 as the cluster bar
    if "CLU12" in seen and v["CLU12"]["CF_Clu_Odometer"] > 0:
      out["odometer"] = round(float(v["CLU12"]["CF_Clu_Odometer"]), 1)
    if self.outside_temp is not None:
      out["outsideTemp"] = self.outside_temp
    # rpm: the DH sends EMS_366 (0x366) 'N', others EMS11 (g_blinker); 0 / missing hides the gauge
    rpm = (v["EMS_366"]["N"] if "EMS_366" in seen else 0.) or (v["EMS11"]["N"] if "EMS11" in seen else 0.)
    if 0. < rpm <= 12000.:
      out["rpm"] = int(round(rpm))
    if "LVR11" in seen:
      step = int(v["LVR11"]["CF_Lvr_GearInf"])
      out["gearStep"] = step if 1 <= step <= 8 else 0
    engine = {}
    if "EMS19" in seen and -50. <= v["EMS19"]["CR_Ems_EngOilTemp"] <= 200.:
      engine["engineTemp"] = round(float(v["EMS19"]["CR_Ems_EngOilTemp"]), 1)
    if "EMS12" in seen and -50. <= v["EMS12"]["TEMP_ENG"] <= 200.:
      engine["coolantTemp"] = round(float(v["EMS12"]["TEMP_ENG"]), 1)
    if engine:
      out["system"] = engine
    pas = v["PAS11"]
    out["parkingSensors"] = {"valid": self.pas_t is not None and self.last_t - self.pas_t < PAS_HOLD_NS,
                             "fl": int(pas["CF_Gway_PASDisplayFLH"]), "fc": int(pas["CF_Gway_PASDisplayFCTR"]),
                             "fr": int(pas["CF_Gway_PASDisplayFRH"]), "rl": int(pas["CF_Gway_PASDisplayRLH"]),
                             "rc": int(pas["CF_Gway_PASDisplayRCTR"]), "rr": int(pas["CF_Gway_PASDisplayRRH"])}
    if "LCA11" in seen:
      out["blindSpotSystemFault"] = int(v["LCA11"]["CF_Lca_Stat"]) >= 3
      # the blind spot cars themselves (as g_blinker's carstate), also when carState has none (no BSM found at start)
      out["leftBsd"] = v["LCA11"]["CF_Lca_IndLeft"] != 0
      out["rightBsd"] = v["LCA11"]["CF_Lca_IndRight"] != 0
    if "SCC12" in seen:
      out["aebSystemFault"] = self.scc.vl["SCC12"]["AEB_Failinfo"] != 0
    return out


def merge(pkt: dict, fields: dict) -> dict:
  """put the cluster fields into a HUD packet (system: only the engine temperatures, the rest stays)"""
  for k, val in fields.items():
    if k == "system" and isinstance(pkt.get("system"), dict):
      pkt["system"].update(val)
    else:
      pkt[k] = val
  return pkt
