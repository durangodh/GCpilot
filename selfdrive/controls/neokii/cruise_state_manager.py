import os
import fastcapnp as capnp

from typing import Dict
from cereal import car
from openpilot.common.constants import CV
from openpilot.common.numpy_fast import clip
from openpilot.common.params import Params
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX
from openpilot.selfdrive.gc.cruise_gap import GAP_PARAM, next_gap, read_gap

V_CRUISE_MIN_CRUISE_STATE = 5  # GC pilot: set speed from 5 km/h (SET, -, RES, at a stop too)

# GC pilot: a long press from the Bluetooth remote is held this many frames (100 Hz), past the 70 of update_buttons()
REMOTE_LONG_FRAMES = 75

V_CRUISE_DELTA_MI = 5 * CV.MPH_TO_KPH
V_CRUISE_DELTA_KM = 10
ButtonType = car.CarState.ButtonEvent.Type


def is_radar_disabler(CP):
  return CP.openpilotLongitudinalControl and CP.sccBus == 0


def create_button_event(cur_but: int, prev_but: int, buttons_dict: Dict[int, capnp.lib.capnp._EnumModule],
                        unpressed: int = 0) -> capnp.lib.capnp._DynamicStructBuilder:
  if cur_but != unpressed:
    be = car.CarState.ButtonEvent(pressed=True)
    but = cur_but
  else:
    be = car.CarState.ButtonEvent(pressed=False)
    but = prev_but
  be.type = buttons_dict.get(but, ButtonType.unknown)
  return be


class CruiseStateManager:
  # 현대기아 전용(hyundai carstate·carcontroller·hyundaican_community, SpeedController는 self.hyundai일 때만 사용)
  __instance = None

  @classmethod
  def __getInstance(cls):
    return cls.__instance

  @classmethod
  def instance(cls):
    cls.__instance = cls()
    cls.instance = cls.__getInstance
    return cls.__instance

  def __init__(self):
    self.params = Params()

    self.available = False
    self.enabled = False
    self.speed = V_CRUISE_MIN_CRUISE_STATE * CV.KPH_TO_MS
    # as the reference (CruiseHelper _cruise_speed_initialized): once cruise has had a set speed (since cruise main on),
    # RES with cruise off brings that set speed back as it is; before that, the speed now
    self.speed_initialized = False
    self.available_last = False
    # the distance button is the following gap (SccGapAdjust 1..4, as the phone ROM)
    self.leadDistanceBars = read_gap(self.params)

    self.prev_speed = 0
    self.prev_main_buttons = 0
    self.prev_cruise_button = 0
    self.button_events = None

    self.prev_btn = ButtonType.unknown
    self.btn_count = 0
    self.btn_long_pressed = False
    self.is_cruise_enabled = False

    self.prev_brake_pressed = False

    self.is_metric = self.params.get_bool('IsMetric')
    self.cruise_state_control = self.params.get_bool('CruiseStateControl')

    # GC pilot: g_blinker's auto-resume after the brake / with the gas (s20/controls/cruise_resume.py, Cruise panel)
    self.resume = None
    if os.path.exists("/etc/npilot-rootfs-version"):
      from s20.controls.cruise_resume import CruiseResume
      self.resume = CruiseResume()
    # GC pilot: road speed limit set speed (s20/controls/cruise_auto.py, Cruise panel; off by default)
    self.auto = None
    if os.path.exists("/etc/npilot-rootfs-version"):
      from s20.controls.cruise_auto import CruiseAuto
      self.auto = CruiseAuto()

    # GC pilot: g_blinker's Bluetooth remote cruise buttons (s20/glb/hud_remote.py RemoteButtonSource; g_blinker's
    # hyundai interface adds them to the wheel buttons): RES / SET / GAP / cancel, short and long, as the wheel's
    self.remote = None
    self.remote_button = 0
    if os.path.exists("/etc/npilot-rootfs-version"):
      from s20.glb.hud_remote import RemoteButtonSource
      self.remote = RemoteButtonSource(long_delay=REMOTE_LONG_FRAMES)

  def update_remote(self, buttons_dict):
    """the remote's press as the wheel's raw button value (0 none). The panda allows openpilot longitudinal only
    after the real wheel's SET / RES (CLU11), so with cruise off the remote's RES / SET are not taken: it changes the
    set speed, the gap and cancels, but does not engage."""
    raw = {v: k for k, v in buttons_dict.items()}
    for name, pressed in self.remote.poll():
      btn = getattr(ButtonType, name, None)
      if not pressed:
        self.remote_button = 0
      elif btn in (ButtonType.accelCruise, ButtonType.decelCruise) and not self.enabled:
        continue
      else:
        self.remote_button = raw.get(btn, 0)

  def is_resume_spam_allowed(self, CP):
    if is_radar_disabler(CP):
      return False
    return not self.cruise_state_control

  def is_set_speed_spam_allowed(self, CP):
    return self.is_resume_spam_allowed(CP)

  # CS - CarState cereal message
  def update(self, CS, main_buttons, cruise_buttons, buttons_dict, available=-1, cruise_state_control=True):

    if available >= 0:
      self.available = available
    elif main_buttons[-1] != self.prev_main_buttons and main_buttons[-1]:
      self.available = not self.available
    if self.available and not self.available_last:
      self.speed_initialized = False  # cruise main on: RES starts from the speed now (the reference)
    self.available_last = self.available

    self.prev_main_buttons = main_buttons[-1]

    cruise_button = cruise_buttons[-1]
    if self.remote is not None:
      self.update_remote(buttons_dict)
      if cruise_button == 0:  # the wheel wins
        cruise_button = self.remote_button
    if cruise_button != self.prev_cruise_button:
      self.button_events = [create_button_event(cruise_button, self.prev_cruise_button, buttons_dict)]
      if cruise_button != 0 and self.prev_cruise_button != 0:
        self.button_events.append(create_button_event(0, self.prev_cruise_button, buttons_dict))
        self.prev_cruise_button = 0
      else:
        self.prev_cruise_button = cruise_button

    button = self.update_buttons()
    if button != ButtonType.unknown:
      was_enabled = self.enabled
      self.update_cruise_state(CS, int(round(self.speed * CV.MS_TO_KPH)), button)
      if self.resume is not None:
        if button == ButtonType.cancel:
          self.resume.disarm()
        elif self.enabled and not was_enabled:
          self.resume.arm()

    if not self.available:
      self.enabled = False
      if self.resume is not None:
        self.resume.disarm()

    # GC pilot: before the brake below turns cruise off, so it sees cruise was on when the brake came
    if self.resume is not None and self.available:
      resume_kph = self.resume.update(CS, self.enabled, self.speed * CV.MS_TO_KPH)
      if resume_kph is not None:
        self.enabled = True
        self.speed_initialized = True
        self.speed = clip(resume_kph, V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX) * CV.KPH_TO_MS
    if self.auto is not None and self.available:
      lead_d, lead_v = (self.resume.lead_d, self.resume.lead_v_kph) if self.resume is not None else (0., 0.)
      auto_kph = self.auto.update(CS, self.enabled, self.speed * CV.MS_TO_KPH, lead_d, lead_v)
      if auto_kph is not None:
        self.speed = clip(round(auto_kph, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX) * CV.KPH_TO_MS

    if self.prev_brake_pressed != CS.brakePressed and CS.brakePressed:
      self.enabled = False
    self.prev_brake_pressed = CS.brakePressed

    CS.cruiseState.available = self.available

    if cruise_state_control:
      CS.cruiseState.enabled = self.enabled
      CS.cruiseState.standstill = False
      CS.cruiseState.speed = self.speed
      CS.cruiseState.leadDistanceBars = self.leadDistanceBars

  def update_buttons(self):
    if self.button_events is None:
      return ButtonType.unknown

    btn = ButtonType.unknown

    if self.btn_count > 0:
      self.btn_count += 1

    for b in self.button_events:
      if b.pressed and self.btn_count == 0 \
          and (
          b.type == ButtonType.accelCruise
          or b.type == ButtonType.decelCruise
          or b.type == ButtonType.gapAdjustCruise
          or b.type == ButtonType.cancel
      ):
        self.btn_count = 1
        self.prev_btn = b.type

      elif not b.pressed and self.btn_count > 0:
        if not self.btn_long_pressed:
          btn = b.type
        self.btn_long_pressed = False
        self.btn_count = 0

    if self.btn_count > 70:
      self.btn_long_pressed = True
      btn = self.prev_btn
      self.btn_count %= 70

    return btn

  def update_cruise_state(self, CS, v_cruise_kph, btn):

    if self.enabled:
      if not self.btn_long_pressed:
        if btn == ButtonType.accelCruise:
          v_cruise_kph += 1 if self.is_metric else 1 * CV.MPH_TO_KPH
        elif btn == ButtonType.decelCruise:
          v_cruise_kph -= 1 if self.is_metric else 1 * CV.MPH_TO_KPH
      else:
        v_cruise_delta = V_CRUISE_DELTA_KM if self.is_metric else V_CRUISE_DELTA_MI
        if btn == ButtonType.accelCruise:
          v_cruise_kph += v_cruise_delta - v_cruise_kph % v_cruise_delta
        elif btn == ButtonType.decelCruise:
          v_cruise_kph -= v_cruise_delta - -v_cruise_kph % v_cruise_delta
    else:

      if not self.btn_long_pressed:
        if btn == ButtonType.decelCruise and not self.enabled:
          self.enabled = True
          v_cruise_kph = CS.vEgoCluster * CV.MS_TO_KPH
          if CS.vEgoCluster < 0.1:
            v_cruise_kph = clip(round(v_cruise_kph, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX)
          else:
            v_cruise_kph = clip(round(v_cruise_kph, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX)
        elif btn == ButtonType.accelCruise and not self.enabled:
          self.enabled = True
          # as the reference: the set speed before the brake / cancel as it is (also below the speed now: the car slows
          # to it), the speed now when there was none since cruise main on
          if self.speed_initialized:
            v_cruise_kph = clip(round(self.speed * CV.MS_TO_KPH, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX)
          else:
            v_cruise_kph = clip(round(CS.vEgoCluster * CV.MS_TO_KPH, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX)
          # RES brings the road limit + AutoRoadSpeedLimitOffset back (s20/controls/cruise_auto.py); the old
          # nav link's road limit (SpeedLimiter, naviData) is off on the phone ROM
          res_kph = self.auto.res_speed() if self.auto is not None else None
          if res_kph is not None:
            v_cruise_kph = max(v_cruise_kph, res_kph)

    if btn == ButtonType.gapAdjustCruise:
      if not self.btn_long_pressed:
        # a short press steps the gap 4 -> 3 -> 2 -> 1 -> 4 (as the phone ROM)
        self.leadDistanceBars = next_gap(self.leadDistanceBars)
        self.params.put_nonblocking(GAP_PARAM, self.leadDistanceBars)

    if btn == ButtonType.cancel:
      self.enabled = False

    v_cruise_kph = clip(round(v_cruise_kph, 1), V_CRUISE_MIN_CRUISE_STATE, V_CRUISE_MAX)
    self.speed = v_cruise_kph * CV.KPH_TO_MS
    if self.enabled:
      self.speed_initialized = True
