"""The start from a stop for a light (SignalStart): the big model decides by the whole picture, and the green of a pedestrian light beside the
road can look like its own.

Standing with no car ahead, the car is held until
- the nav app's light for its way is not red or yellow (where the app knows it, close ahead), nor the road camera's red
  (signal_light.py), and
- the model has wanted to go for GO_S without a break; at once where the nav app or the camera says green,
- or, with SignalStart 1 (notice only), the driver presses the gas: the model's wish only sounds.
The gas always lets it go. It only holds a car that stands: it never brakes a moving one and never starts one."""
from openpilot.common.realtime import DT_MDL

AUTO, NOTICE = 0, 1
RED, YELLOW, GREEN = 1, 2, 3  # longitudinalPlan.navSignal
GO_S = 1.0
NAV_NEAR_M = 60.0   # a light farther away is another junction's
NEAR_LEAD_M = 15.0  # a car ahead to start behind, not one on the other side of the junction
LEAD_S = 0.5        # it comes or goes: not a radar gap, not one that crosses
OFF_V_EGO = 1.0     # m/s, the car is off
DRIVER_S = 5.0      # after the gas, for a car that has not moved yet


def read_signal_start(params):
  return NOTICE if params.get("SignalStart", return_default=True) == NOTICE else AUTO


class SignalStart:
  def __init__(self, dt=DT_MDL):
    self.dt = dt
    self.reset()

  def reset(self):
    self.stopped = False   # stands at a light, first in line
    self.hold = False
    self.ready = False     # notice only: the driver may go
    self.go_s = 0.0
    self.driver_s = 0.0
    self.stood_s = self.lead_s = 0.0

  def update(self, mode, CS, active, lead, go, nav_signal=0, nav_distance=-1.0, camera=0):
    """active: the car drives itself and stops by the model. lead: radarState.leadOne. go: the model wants to go.
    camera: RED, GREEN or 0 -> hold"""
    self.driver_s = DRIVER_S if CS.gasPressed else max(0.0, self.driver_s - self.dt)
    if not active or CS.gasPressed or CS.vEgo > OFF_V_EGO:
      driver_s = self.driver_s
      self.reset()
      self.driver_s = 0.0 if CS.vEgo > OFF_V_EGO else driver_s
      return False
    near = lead.status and lead.dRel < NEAR_LEAD_M
    self.lead_s = self.lead_s + self.dt if near else 0.0
    self.stood_s = self.stood_s + self.dt if CS.standstill and not near and not go else 0.0
    if self.stood_s >= LEAD_S:
      self.stopped = True
    elif self.lead_s >= LEAD_S:
      self.stopped = False
    self.go_s = self.go_s + self.dt if go else 0.0
    if not self.stopped or self.driver_s > 0.0:
      self.hold = self.ready = False
      return False

    nav = nav_signal if 0.0 < nav_distance <= NAV_NEAR_M else 0
    red = (nav in (RED, YELLOW) and not CS.rightBlinker) or camera == RED  # to the right it is not the nav app's light that counts
    wants = not red and (self.go_s >= GO_S - 1e-6 or (go and GREEN in (nav, camera)))
    self.ready = wants and mode == NOTICE
    # once let go it stays so while the model wants it: the brake takes a moment to come off
    self.hold = not wants or mode == NOTICE
    return self.hold
