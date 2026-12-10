from types import SimpleNamespace as NS

import numpy as np

from openpilot.selfdrive.modeld.constants import ModelConstants
from s20.controls.conditional_autospeed import ConditionalAutospeed, Status

T = np.array(ModelConstants.T_IDXS)


def model(v=20.0, curvature=0.0, stop_at=None, lead_v=None, lane_width=3.5):
  vel = np.full_like(T, v)
  if stop_at is not None:
    vel = np.clip(v * (1 - T / stop_at), 0, None)
  pos = np.concatenate(([0], np.cumsum((vel[:-1] + vel[1:]) / 2 * np.diff(T))))
  lines = [NS(y=np.full_like(T, y)) for y in (-1.75 - lane_width, -1.75, 1.75, 1.75 + lane_width)]
  edges = [NS(y=np.full_like(T, -10.)), NS(y=np.full_like(T, 10.))]
  leads = [NS(v=[lead_v] * 6 if lead_v is not None else [0.] * 6)]
  return NS(velocity=NS(x=vel, t=T), position=NS(x=pos, y=np.zeros_like(T)), orientationRate=NS(z=vel * curvature * (T >= 3.0)),
            leadsV3=leads, laneLines=lines, roadEdges=edges, action=NS(shouldStop=stop_at is not None))


def sm(v_ego=20.0, mdl=None, lead=None, standstill=False, left=False, curvature=0.0):
  lead = lead or NS(status=False, dRel=0., vLead=0., aLeadK=0.)
  return {'carState': NS(standstill=standstill, leftBlinker=left, rightBlinker=False),
          'modelV2': mdl or model(v_ego), 'radarState': NS(leadOne=lead),
          'controlsState': NS(curvature=curvature), 'liveParameters': NS(roll=0.)}


def run(c, s, n=40, stop_lights=False, v_ego=None):
  v = v_ego if v_ego is not None else s['modelV2'].velocity.x[0]
  out = False
  for _ in range(n):
    out = c.update(True, v, 1.45, stop_lights, False, s)
  return out


def test_straight_road_no_condition():
  c = ConditionalAutospeed()
  assert not run(c, sm(20.0))
  assert c.status == Status.OFF


def test_curve_ahead_turns_on_after_a_second():
  c = ConditionalAutospeed()
  s = sm(20.0, model(20.0, curvature=0.006))  # 170 m radius 3 s ahead at 72 km/h: 2.4 m/s²
  assert not run(c, s, n=5)
  assert run(c, s)
  assert c.status == Status.CURVE
  c.curve = False
  assert not run(c, s)


def test_curve_not_while_following_a_lead():
  c = ConditionalAutospeed()
  c.lead = False
  s = sm(20.0, model(20.0, curvature=0.006, lead_v=20.0), lead=NS(status=True, dRel=30., vLead=20., aLeadK=0.))
  assert not run(c, s)


def test_stopped_lead():
  c = ConditionalAutospeed()
  s = sm(15.0, model(15.0, lead_v=0.0), lead=NS(status=True, dRel=40., vLead=0., aLeadK=0.))
  assert run(c, s)
  assert c.status == Status.LEAD
  c.lead = False
  c.slow_lead_detected = False
  assert not run(c, s)


def test_same_speed_lead_far_enough_is_not_slow():
  c = ConditionalAutospeed()
  s = sm(20.0, model(20.0, lead_v=20.0), lead=NS(status=True, dRel=40., vLead=20., aLeadK=0.))
  assert not run(c, s)


def test_blinker_below_speed():
  c = ConditionalAutospeed()
  s = sm(8.0, model(8.0), left=True)
  assert not run(c, s)  # 0 = off
  c.signal_speed = 40 / 3.6
  assert run(c, s)
  assert c.status == Status.SIGNAL


def test_blinker_with_a_lane_on_that_side_above_lane_change_speed():
  c = ConditionalAutospeed()
  c.signal_speed = 100 / 3.6
  c.lane_change_speed = 10.0
  run(c, sm(15.0, model(15.0)))  # the lane is seen before the blinker
  assert not run(c, sm(15.0, model(15.0), left=True))


def test_below_speed_with_release_margin():
  c = ConditionalAutospeed()
  c.below_speed = 30 / 3.6
  assert run(c, sm(7.0, model(7.0)))
  assert c.status == Status.SPEED
  assert run(c, sm(8.5, model(8.5)), v_ego=8.5)    # 8.33 + 0.5
  assert not run(c, sm(9.0, model(9.0)), v_ego=9.0)


def test_red_light_only_with_traffic_lights_off():
  c = ConditionalAutospeed()
  s = sm(15.0, model(15.0, stop_at=6.0))
  assert not run(c, s, stop_lights=False)
  assert run(c, s, stop_lights=True)
  assert c.status == Status.STOP_LIGHT


def test_standstill_keeps_red_light_not_lead():
  c = ConditionalAutospeed()
  s = sm(0.0, model(0.0, stop_at=1.0), standstill=True)
  assert run(c, s, stop_lights=True)
  c2 = ConditionalAutospeed()
  c2.active, c2.status = True, Status.LEAD
  assert not run(c2, sm(0.0, model(0.0, stop_at=1.0), standstill=True), stop_lights=False)


def test_disabled_resets():
  c = ConditionalAutospeed()
  s = sm(20.0, model(20.0, curvature=0.006))
  assert run(c, s)
  assert not c.update(False, 20.0, 1.45, False, False, s)
  assert c.curvature_filter.x == 0


def test_driving_in_a_curve():
  c = ConditionalAutospeed()
  assert run(c, sm(15.0, model(15.0), curvature=0.007))  # 1.6 m/s² now
  assert c.status == Status.CURVE


def test_no_model_curve_while_the_map_does_curves():
  c = ConditionalAutospeed()
  c.map_curve = True
  assert not run(c, sm(20.0, model(20.0, curvature=0.006)))
