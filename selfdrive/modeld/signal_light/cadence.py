"""When the next picture is looked at, and when none is: the reference's."""
import time

PERIOD_S = .05          # 20 pictures a second at most
DUTY, WAIT_DUTY = .5, .7  # of one core of the Jetson, the second one while a red light is waited for
WAIT_S = .6             # after the last look at the red one
GAP_S = .25
REST_S = 1.
CAR_AGE_S, STATE_AGE_S, STOPPED_AGE_S = .10, .25, .13


def next_delay(wall, cpu, waiting):
  """s from now on. wall: since this picture was taken up, cpu: the Jetson's seconds for it"""
  return max(0., max(PERIOD_S, cpu / (WAIT_DUTY if waiting else DUTY)) - wall)


class RedWait:
  """the car stands in D at a red light that is seen: its green is looked for more often"""
  def __init__(self):
    self.last = self.red = None

  def update(self, seconds, stopped, result):
    """seconds: the picture's time -> waiting"""
    if self.last is None or not 0. < seconds - self.last <= GAP_S:
      self.red = None
    self.last = seconds
    if not stopped or result['state'] == 'green':
      self.red = None
    elif result['state'] == 'red' and any(t['age'] == 0 and t['state'] == 'red' and t['support_state'] == 'red' and t['seen_red']
                                          for t in result['tracks']):
      self.red = seconds
    return self.red is not None and seconds - self.red <= WAIT_S


def fresh(sm, service, age):
  return sm.seen[service] and sm.valid[service] and 0 <= time.monotonic() - sm.logMonoTime[service] / 1e9 <= age


def stopped_in_drive(sm):
  cs = sm['carState']
  return bool(fresh(sm, 'carState', STOPPED_AGE_S) and cs.canValid and not cs.canTimeout and cs.gearShifter == 'drive' and cs.standstill
              and abs(cs.vEgo) < .1 and not cs.gasPressed)


class ParkRest:
  """in P, still, no pedal and not engaged for a second: nothing is looked at. It ends with the first message that says otherwise; a stop in D
  is never one."""
  def __init__(self):
    self.since = None

  def update(self, sm):
    cs, ss = sm['carState'], sm['selfdriveState']
    parked = (fresh(sm, 'carState', CAR_AGE_S) and fresh(sm, 'selfdriveState', STATE_AGE_S) and cs.canValid and not cs.canTimeout
              and cs.gearShifter == 'park' and cs.standstill and abs(cs.vEgo) < .1 and not cs.brakePressed and not cs.gasPressed
              and not ss.enabled and not ss.active)
    now = time.monotonic()
    if not parked:
      self.since = None
    elif self.since is None:
      self.since = now
    return self.since is not None and now - self.since >= REST_S
