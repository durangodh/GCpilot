from s20.controls.green_start import GREEN_CONFIRM_S, START_TIMEOUT_S, GreenStart, Light, light_of

DT = 0.05


def step(g, n=1, **kw):
  args = dict(enabled=True, v_ego=0.0, standstill=True, lead=False, blinker=False, gas=False, brake=False,
              model_state=0, nav_signal=0)
  args.update(kw)
  out = False
  for _ in range(n):
    out = g.update(**args)
  return out


def red_then_green(g, **kw):
  step(g, 20, model_state=1)
  return step(g, int(GREEN_CONFIRM_S / DT) + 1, model_state=2, **kw)


def test_light_nav_first():
  assert light_of(2, 1) == Light.red      # nav red vetoes the model's green
  assert light_of(1, 3) == Light.green    # nav green over the model's red
  assert light_of(2, 0) == Light.green
  assert light_of(0, 0) == Light.off


def test_starts_after_red_turns_green():
  g = GreenStart()
  assert red_then_green(g)
  assert g.active


def test_needs_the_green_held():
  g = GreenStart()
  step(g, 20, model_state=1)
  assert not step(g, int(GREEN_CONFIRM_S / DT) - 2, model_state=2)
  assert not step(g, 1, model_state=0)  # a flicker restarts the count
  assert not step(g, int(GREEN_CONFIRM_S / DT) - 2, model_state=2)


def test_no_start_without_a_red_first():
  g = GreenStart()
  assert not step(g, 40, model_state=2)


def test_no_start_with_lead_blinker_or_brake():
  for kw in ({"lead": True}, {"blinker": True}, {"brake": True}):
    assert not red_then_green(GreenStart(), **kw)


def test_off_without_enabled_or_with_gas():
  assert not red_then_green(GreenStart(), enabled=False)
  assert not red_then_green(GreenStart(), gas=True)


def test_nav_green_starts_nav_red_stops():
  g = GreenStart()
  step(g, 20, nav_signal=1)
  assert step(g, int(GREEN_CONFIRM_S / DT) + 1, nav_signal=3, model_state=1)
  assert not step(g, 1, nav_signal=1, standstill=False, v_ego=0.5)  # nav red again: the model's stop is back
  assert not g.active


def test_ends_once_started_or_after_timeout():
  g = GreenStart()
  red_then_green(g)
  assert step(g, 10, standstill=False, v_ego=2.0)
  assert not step(g, 1, standstill=False, v_ego=3.5)
  g = GreenStart()
  red_then_green(g)
  assert not step(g, int(START_TIMEOUT_S / DT) + 2)


def test_ends_on_lead_or_blinker():
  for kw in ({"lead": True}, {"blinker": True}):
    g = GreenStart()
    red_then_green(g)
    assert not step(g, 1, **kw)


def test_moving_away_disarms():
  g = GreenStart()
  step(g, 20, model_state=1)
  step(g, 1, standstill=False, v_ego=2.0)  # crept on: not a stop at the light any more
  assert not step(g, int(GREEN_CONFIRM_S / DT) + 1, model_state=2)


def test_signal_stop_go():
  from s20.controls.green_start import GO_SHOWN_S, signal_stop_go
  g = GreenStart()
  assert signal_stop_go(g, True, True, True, False, False) == 1     # the model slows for a red light
  assert signal_stop_go(g, True, True, False, False, True) == 0     # a lead slows the car, not the light
  assert signal_stop_go(g, True, True, False, True, False) == 1     # standing at the red light, front of the line
  assert signal_stop_go(g, True, True, False, True, True) == 0      # standing behind a car
  assert signal_stop_go(g, False, True, True, True, False) == 0     # Autospeed off / not engaged
  red_then_green(g)
  assert signal_stop_go(g, True, False, False, True, False) == 2    # "신호감지 출발"
  step(g, int(GO_SHOWN_S / DT) + 1, standstill=False, v_ego=5.0)
  assert signal_stop_go(g, True, False, False, False, False) == 0


def test_skip_signal_stop():
  from s20.controls.green_start import skip_signal_stop
  assert skip_signal_stop(False, True, 10.0)       # off, a red ahead, moving: no stop for it
  assert not skip_signal_stop(True, True, 10.0)    # on: the model stops as before
  assert not skip_signal_stop(False, False, 10.0)  # no red: the model's plan stays (road, curves)
  assert not skip_signal_stop(False, True, 0.5)    # near a standstill: no launch at a red light


def test_shown_signal():
  from s20.controls.green_start import shown_signal
  assert shown_signal(True, True, 1, 3) == (1, 3)    # Autospeed with its signal stop / go: the light shows
  assert shown_signal(True, False, 1, 3) == (0, 0)   # signal stop / go off: no light on the screen
  assert shown_signal(False, True, 2, 1) == (0, 0)   # Autospeed off: none either
