#!/usr/bin/env python3
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.realtime import Priority, config_realtime_process
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.ldw import LaneDepartureWarning
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
import openpilot.cereal.messaging as messaging
import os


def main():
  config_realtime_process(6, Priority.CTRL_LOW)

  cloudlog.info("plannerd is waiting for CarParams")
  params = Params()
  CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)
  cloudlog.info("plannerd got CarParams: %s", CP.brand)

  ldw = LaneDepartureWarning()
  longitudinal_planner = LongitudinalPlanner(CP)
  lane_planner = None
  if os.getenv("S20") is not None:  # s20: lane line mode (S20LaneLines), the lateral MPC's plan for controlsd
    try:
      from s20.controls.lane_planner import LanePlanner
      lane_planner = LanePlanner(CP)
    except Exception:
      cloudlog.exception("plannerd: no lane planner (lateral MPC not built?)")
  pm = messaging.PubMaster(['longitudinalPlan', 'driverAssistance'] + (['s20LanePlan'] if lane_planner is not None else []))
  s20 = ['s20Mad']  # s20: card's MAD state (cruise gap), not required
  sm = messaging.SubMaster(['carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters'] + s20,
                           poll='modelV2', ignore_alive=s20, ignore_avg_freq=s20, ignore_valid=s20)

  while True:
    sm.update()
    if sm.updated['modelV2']:
      longitudinal_planner.update(sm)
      longitudinal_planner.publish(sm, pm)
      if lane_planner is not None:
        lane_planner.update(sm)
        lane_planner.publish(sm, pm)

      ldw.update(sm.frame, sm['modelV2'], sm['carState'], sm['carControl'])
      msg = messaging.new_message('driverAssistance')
      msg.valid = sm.all_checks()
      msg.driverAssistance.leftLaneDeparture = ldw.left
      msg.driverAssistance.rightLaneDeparture = ldw.right
      pm.send('driverAssistance', msg)


if __name__ == "__main__":
  main()
