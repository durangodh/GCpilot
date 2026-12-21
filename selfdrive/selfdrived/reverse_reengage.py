"""
GC pilot: steering comes back on its own after reversing, as g_blinker's controlsd (update_reverse_reengage):
engaged -> R (reverseGear disengages, silently) -> D -> engaged again once at 5 km/h. Longitudinal is not armed by
this: controlsd's longActive still needs the car's cruise on.
The pending re-engage is dropped on P, on the cruise cancel button, or when the steering main switch is turned off.
"""
from cereal import car, log
from openpilot.common.constants import CV
from openpilot.selfdrive.selfdrived.events import Events, ET
from openpilot.selfdrive.selfdrived.state import ACTIVE_STATES

State = log.SelfdriveState.OpenpilotState
EventName = log.OnroadEvent.EventName
GearShifter = car.CarState.GearShifter
ButtonType = car.CarState.ButtonEvent.Type

REVERSE_REENGAGE_MIN_SPEED = 5.0 * CV.KPH_TO_MS  # g_blinker's threshold


class ReverseReengage:
  def __init__(self):
    self.pending = False

  def update(self, CS, state, events: Events) -> None:
    """CS: this frame's carState; state: the state before this frame's transition"""
    cancel = any(be.type == ButtonType.cancel and be.pressed for be in CS.buttonEvents)
    if cancel or CS.gearShifter == GearShifter.park or not CS.exState.latMain:
      self.pending = False
      return

    if CS.gearShifter == GearShifter.reverse:
      if not self.pending and state in ACTIVE_STATES:
        self.pending = True
      return

    if not self.pending or CS.gearShifter != GearShifter.drive:
      return

    # a short R that never disengaged: nothing to do
    if state in ACTIVE_STATES:
      self.pending = False
      return

    if CS.vEgo < REVERSE_REENGAGE_MIN_SPEED:
      return

    if state == State.disabled and not events.contains(ET.NO_ENTRY):
      events.add(EventName.pcmEnable)
      self.pending = False
