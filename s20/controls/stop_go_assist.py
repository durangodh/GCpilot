"""Low-speed stop & go behind a lead (StopGoLongAssist, Options panel), on the planner's output only.

StopGoLongAssist: 0 off, 1 stop guard, 2 also departure go, 3 also soft stop.
StopGoStopStrength / StopGoStartStrength: 0..10, 5 = the baseline, 0 turns that half off.

- stop guard: 0.1..3 m/s with a stopped lead and no accel planned -> brake at least what stops the car at stop_distance
  behind it, down to -1.5 m/s^2 (-0.7..-2.5 by the stop strength).
- departure go: within 3 s of a standstill, below 3 m/s, a radar lead tracked for 3+ frames pulling away
  (0.3 m/s faster, 0.1 m/s^2 accel, 2.5 m+ ahead) -> no stop, at least 1.2 m/s^2 (0.4..2.2 by the start strength).
- soft stop: below 2 m/s toward a stopped lead with room left -> ease the last braking from -1.5 (2 m/s) to -0.5 (0.5 m/s),
  never weaker than what stops 2.5 m behind it.

Not with gas / brake, while a lane change runs, on a forced decel. Soft stop: only while the plan is the lead MPC's.
Departure: only while the lead MPC follows lead one, not at a red light or a traffic light stop. The reference runs it
in its acc mode with no driving model candidate; here it also overrides the model's lower accel (as the signal start
does), the model's action lags a lead pulling away. No second lead for either.
"""
import math

from openpilot.common.realtime import DT_MDL

LOW_SPEED = 3.0
STOP_GUARD_LEAD_SPEED = 0.3
STOP_GUARD_MIN_ACCEL = -1.5
STOP_GUARD_MIN_GAP = 0.2

SOFT_SPEED = 2.0
SOFT_END_SPEED = 0.5
SOFT_END_ACCEL = -0.5
SOFT_MIN_GAP = 2.5

DEPART_WINDOW = 3.0
DEPART_ACCEL = 1.2
DEPART_LEAD_DV = 0.3
DEPART_LEAD_ACCEL = 0.1
DEPART_MIN_GAP = 2.5
DEPART_TRACK_FRAMES = 3
DEFAULT_STRENGTH = 5


def _level(level):
  return max(0, min(10, int(level)))


def stop_guard_min_accel(level):
  level = _level(level)
  return 0.0 if level == 0 else -0.5 - 0.2 * level


def depart_accel(level):
  level = _level(level)
  return 0.0 if level == 0 else 0.2 + 0.2 * level


def _stopped_lead(a_target, v_ego, lead, top_speed):
  return 0.1 < v_ego < top_speed and a_target <= 0.0 and lead.status and abs(lead.vLead) < STOP_GUARD_LEAD_SPEED


def _stop_accel(v_ego, lead, stop_distance):
  return -(v_ego * v_ego) / (2.0 * max(lead.dRel - stop_distance, STOP_GUARD_MIN_GAP))


def stop_guard(a_target, v_ego, lead, stop_distance, level=DEFAULT_STRENGTH):
  if _level(level) == 0 or not _stopped_lead(a_target, v_ego, lead, LOW_SPEED):
    return a_target
  return min(a_target, max(stop_guard_min_accel(level), _stop_accel(v_ego, lead, stop_distance)))


def soft_stop(a_target, v_ego, lead):
  if not _stopped_lead(a_target, v_ego, lead, SOFT_SPEED) or lead.dRel - SOFT_MIN_GAP <= STOP_GUARD_MIN_GAP:
    return a_target
  frac = min(1.0, max(0.0, (v_ego - SOFT_END_SPEED) / (SOFT_SPEED - SOFT_END_SPEED)))
  floor = SOFT_END_ACCEL + (STOP_GUARD_MIN_ACCEL - SOFT_END_ACCEL) * frac
  return max(a_target, min(floor, _stop_accel(v_ego, lead, SOFT_MIN_GAP)))


def departure_go(v_ego, lead, since_standstill, track_stable):
  return (since_standstill <= DEPART_WINDOW and v_ego < LOW_SPEED and track_stable and lead.status and lead.radar and
          lead.vLead - v_ego > DEPART_LEAD_DV and lead.aLeadK > DEPART_LEAD_ACCEL and lead.dRel > DEPART_MIN_GAP)


class StopGoAssist:
  def __init__(self, dt=DT_MDL):
    self.dt = dt
    self.mode = 0
    self.stop_strength = DEFAULT_STRENGTH
    self.start_strength = DEFAULT_STRENGTH
    # no departure window before the first standstill seen (a planner start at low speed is no "just stopped")
    self.since_standstill = math.inf
    self.track_id = -1
    self.track_frames = 0

  def read_params(self, params):
    self.mode = params.get("StopGoLongAssist", return_default=True) or 0
    self.stop_strength = _level(params.get("StopGoStopStrength", return_default=True) or 0)
    self.start_strength = _level(params.get("StopGoStartStrength", return_default=True) or 0)

  def _update_track(self, lead):
    track = lead.radarTrackId if lead.status and lead.radar and lead.radarTrackId >= 0 else -1
    if track >= 0 and track == self.track_id:
      self.track_frames += 1
    else:
      self.track_id = track
      self.track_frames = 1 if track >= 0 else 0

  def update(self, a_target, should_stop, CS, lead_one, lead_two, lead_mpc, lead_plan, v_cruise, accel_max, stop_distance,
             blocked, red_light):
    """lead_mpc: the lead MPC follows lead one. lead_plan: the chosen plan is that one.
    blocked: reset / gas / brake / lane change / forced decel. red_light: a red light or a traffic light stop is on.
    Returns (a_target, should_stop)."""
    v_ego = CS.vEgo
    self.since_standstill = 0.0 if CS.standstill else self.since_standstill + self.dt
    self._update_track(lead_one)
    if self.mode <= 0 or blocked:
      return a_target, should_stop

    one_lead = not lead_two.status
    if self.stop_strength > 0:
      a_target = stop_guard(a_target, v_ego, lead_one, stop_distance, self.stop_strength)
    if self.mode >= 3 and lead_plan and one_lead:
      a_target = soft_stop(a_target, v_ego, lead_one)
    if (self.mode >= 2 and self.start_strength > 0 and lead_mpc and one_lead and v_cruise > v_ego and accel_max > 0. and not red_light and
        departure_go(v_ego, lead_one, self.since_standstill, self.track_frames >= DEPART_TRACK_FRAMES)):
      should_stop = False
      a_target = max(a_target, min(depart_accel(self.start_strength), accel_max, (v_cruise - v_ego) / self.dt))
    return a_target, should_stop
