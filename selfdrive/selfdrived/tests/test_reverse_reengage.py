from cereal import car, log
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.selfdrive.selfdrived.reverse_reengage import ReverseReengage, REVERSE_REENGAGE_MIN_SPEED

State = log.SelfdriveState.OpenpilotState
EventName = log.OnroadEvent.EventName
GearShifter = car.CarState.GearShifter


def cs(gear, v=0.0, lat_main=True, cancel=False):
  c = car.CarState.new_message()
  c.gearShifter = gear
  c.vEgo = v
  c.exState.latMain = lat_main
  if cancel:
    c.buttonEvents = [car.CarState.ButtonEvent(type=car.CarState.ButtonEvent.Type.cancel, pressed=True)]
  return c


def step(rr, c, state):
  ev = Events()
  rr.update(c, state, ev)
  return EventName.pcmEnable in ev.names


def test_reengages_after_reverse_at_speed():
  rr = ReverseReengage()
  assert not step(rr, cs(GearShifter.reverse), State.enabled)
  assert not step(rr, cs(GearShifter.reverse), State.disabled)
  assert not step(rr, cs(GearShifter.drive, 1.0), State.disabled)  # below 5 km/h: wait
  assert step(rr, cs(GearShifter.drive, REVERSE_REENGAGE_MIN_SPEED + 0.1), State.disabled)
  assert not step(rr, cs(GearShifter.drive, 5.0), State.disabled)  # only once


def test_not_when_reverse_was_not_engaged():
  rr = ReverseReengage()
  step(rr, cs(GearShifter.reverse), State.disabled)
  assert not step(rr, cs(GearShifter.drive, 5.0), State.disabled)


def test_park_cancel_or_main_off_drop_it():
  for c in (cs(GearShifter.park), cs(GearShifter.drive, 0.5, cancel=True), cs(GearShifter.drive, 0.5, lat_main=False)):
    rr = ReverseReengage()
    step(rr, cs(GearShifter.reverse), State.enabled)
    step(rr, c, State.disabled)
    assert not step(rr, cs(GearShifter.drive, 5.0), State.disabled)
