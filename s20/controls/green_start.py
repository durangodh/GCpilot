"""
Green start assist (GreenStartAssist, on by default): with Autospeed on the driving model also holds the car at a
red light, and at the front of the line it starts again only when the model itself lets go, which it sometimes does
late or not at all after the light turns green (the driver then taps the gas).

Like carrot's start guard (selfdrive/carrot/carrot_functions.py: a red -> green change, the green held >= 700 ms,
the car stopped, no blinker, no driver input), this lets the planner leave the driving model's stop out
(longitudinal_planner: the e2e candidate) for one start:

  - armed when the car stands still after a red light: the nav app's signal for ego's way red, or the driving model's
    red (s20/controls/signal_display.py, the screen's top middle light)
  - fires when, still standing, no lead car, no blinker, no gas or brake, the light is green for GREEN_CONFIRM_S: the
    nav's green, or, with no nav signal, the model's green (a nav red or yellow vetoes the model's green)
  - then the start runs on lead following and the set speed only (the radar lead stays in the MPC) until the car
    has started (START_DONE_MS) or START_TIMEOUT_S; a lead, a blinker, the brake, the gas or a nav red ends it
"""
from enum import IntEnum

DT = 0.05               # s, the planner's step
GREEN_CONFIRM_S = 0.7   # s of green before the start (carrot's >= 700 ms fresh green)
START_DONE_MS = 3.0     # m/s, started: the model's stop is used again
START_TIMEOUT_S = 5.0   # s, at most this long without the model's stop
STANDSTILL_MS = 0.1     # m/s
GO_SHOWN_S = 2.0        # s, "신호감지 출발" after the start (longitudinalPlan.signalStopGo 2)
SIGNAL_SKIP_MIN_MS = 1.5  # m/s: below it the model's stop stays even with the signal stop off (no launch at a red)


class Light(IntEnum):
  off = 0
  red = 1
  green = 2


def light_of(model_state: int, nav_signal: int) -> Light:
  """model_state signal_display.TrafficState (0 off, 1 red, 2 green), nav_signal longitudinalPlan.navSignal
  (0 none, 1 red, 2 yellow, 3 green): the nav app's signal first, the model's light without one"""
  if nav_signal in (1, 2):
    return Light.red
  if nav_signal == 3:
    return Light.green
  if model_state == 1:
    return Light.red
  if model_state == 2:
    return Light.green
  return Light.off


class GreenStart:
  def __init__(self):
    self.go_left = 0.0
    self.reset()

  def reset(self):
    self.armed = False
    self.green_t = 0.0
    self.active_t = -1.0  # < 0: not starting

  @property
  def active(self) -> bool:
    return self.active_t >= 0.0

  def update(self, enabled: bool, v_ego: float, standstill: bool, lead: bool, blinker: bool, gas: bool, brake: bool,
             model_state: int, nav_signal: int) -> bool:
    """-> True while the planner leaves the driving model's stop out"""
    light = light_of(model_state, nav_signal)
    stopped = standstill or v_ego < STANDSTILL_MS
    self.go_left = max(0.0, self.go_left - DT)

    if not enabled or gas:
      self.reset()
      return False

    if self.active:
      self.active_t += DT
      if lead or blinker or brake or nav_signal in (1, 2) or v_ego > START_DONE_MS or self.active_t > START_TIMEOUT_S:
        self.reset()
        return False
      return True

    if not stopped:
      self.armed = False
      self.green_t = 0.0
      return False

    if light == Light.red:
      self.armed = True
      self.green_t = 0.0
    elif light == Light.green and self.armed:
      self.green_t += DT
    else:
      self.green_t = 0.0

    if self.armed and self.green_t >= GREEN_CONFIRM_S - 1e-6 and not (lead or blinker or brake):
      self.armed = False
      self.green_t = 0.0
      self.active_t = 0.0
      self.go_left = GO_SHOWN_S
      return True
    return False


def signal_stop_go(green: GreenStart, enabled: bool, red: bool, e2e_in_control: bool, stopped: bool, lead: bool) -> int:
  """longitudinalPlan.signalStopGo for the "신호감지 정지" / "신호감지 출발" alerts (selfdrived s20SignalStop / s20SignalGo,
  on the S20 screen, the HUD app and the car's HUD): 2 for GO_SHOWN_S after the green start, 1 while the driving model
  slows the car for a red light (the plan's e2e source) or the car stands at it with no lead, else 0"""
  if not enabled:
    return 0
  if green.go_left > 0.0:
    return 2
  if red and (e2e_in_control or (stopped and not lead)):
    return 1
  return 0


def skip_signal_stop(signal_on: bool, red: bool, v_ego: float) -> bool:
  """AutospeedSignal off (Autospeed's "신호감지 정지·출발"): leave the driving model's plan out while it shows a red
  light (the nav app's red / yellow, else the model's red of signal_display), so Autospeed keeps the road and curves
  but does not stop for lights; the driver does. Not near a standstill (SIGNAL_SKIP_MIN_MS), so a car stopped at a red
  light does not move off by it"""
  return (not signal_on) and red and v_ego > SIGNAL_SKIP_MIN_MS


def shown_signal(autospeed: bool, signal_on: bool, model_state: int, nav_signal: int) -> tuple[int, int]:
  """the traffic light the screen and the HUD show (longitudinalPlan.trafficState, navSignal): none unless
  Autospeed and its signal stop / go are both on (on request: with the signal settings off, no light on the screen)"""
  if not (autospeed and signal_on):
    return 0, 0
  return int(model_state), int(nav_signal)
