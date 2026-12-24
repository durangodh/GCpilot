from types import SimpleNamespace as NS

import numpy as np

from openpilot.selfdrive.navigation import map_client
from openpilot.selfdrive.navigation.map_client import MapInput
from openpilot.selfdrive.navigation.mapsd import RouteIds, route_points, vehicle_position

LAT, LON = 37.5, 127.0


def test_the_nav_app_route_is_the_map_route():
  route = {'polyline': [{'lat': LAT, 'lon': LON}, {'lat': LAT + .001, 'lng': LON}, 'bad', {'lat': LAT + .002}]}
  assert route_points(route).tolist() == [[LON, LAT], [LON, LAT + .001]]
  near = {'polyline': [], 'polyline_near': [{'lat': LAT, 'lon': LON}, {'lat': LAT, 'lon': LON + .001}]}
  assert len(route_points(near)) == 2
  assert len(route_points(None)) == 0 and len(route_points({'polyline': [{'lat': LAT, 'lon': LON}]})) == 0


def test_a_new_route_gets_a_new_nonzero_id():
  ids = RouteIds()
  a = np.array([[LON, LAT], [LON, LAT + .001]])
  first = ids.update(a)
  assert first != 0 and ids.update(a.copy()) == first
  assert ids.update(np.array([[LON, LAT], [LON, LAT + .002]])) not in (0, first)
  assert ids.update(np.empty((0, 2))) == 0


def test_the_vehicle_position_while_fresh():
  state = {'route_fresh': True, 'vehicle': {'lat': LAT, 'lon': LON, 'speed_kph': 36.0}}
  root = {'stream_updated_at_ms': {'vehicle': 999_500}}
  gps = vehicle_position(state, root, 1000.0, 50.0)
  assert (gps.latitude, gps.longitude) == (LAT, LON) and abs(gps.speed - 10.) < 1e-9 and abs(gps.time - 49.5) < 1e-9
  assert vehicle_position(state, {'stream_updated_at_ms': {'vehicle': 990_000}}, 1000.0, 50.0) is None  # 10 s old
  assert vehicle_position(dict(state, route_fresh=False), root, 1000.0, 50.0) is None
  assert vehicle_position({'route_fresh': True, 'vehicle': {'lat': 0.0, 'lon': 0.0}}, root, 1000.0, 50.0) is None


class FakeClient:
  def __init__(self, image, eof, sof):
    self.buf = NS(width=256, height=256, data=image.tobytes())
    self.timestamp_eof, self.timestamp_sof = eof, sof

  def is_connected(self):
    return True

  def recv(self, _):
    buf, self.buf = self.buf, None
    return buf


def test_the_map_goes_in_while_fresh_for_a_route(monkeypatch):
  monkeypatch.setattr(map_client.time, 'monotonic', lambda: 10.)
  image = np.full((256, 256), 7, np.uint8)
  client = MapInput()
  client.client = FakeClient(image, int(9.8e9), 3)
  model = NS(nav_map=True)
  assert (client.update(model, True) == 7).all()
  assert client.update(model, False) is None  # no fresh guidance
  assert client.update(NS(nav_map=False), True) is None  # a model without the map input
  client.client = FakeClient(image, int(9.0e9), 3)
  assert client.update(model, True) is not None  # 1 s old: the phone may draw that slowly
  client.client = FakeClient(image, int(8.4e9), 3)
  assert client.update(model, True) is None  # 1.6 s old
  client.client = FakeClient(image, int(9.9e9), 0)
  assert client.update(model, True) is None  # no route


class FakeSM(dict):
  def __init__(self, age=.1, valid=True):
    super().__init__(navInstruction=NS(maneuverType='turn', maneuverModifier='right', maneuverDistance=100.))
    self.valid, self.recv_time = {'navInstruction': valid}, {'navInstruction': 10. - age}


def test_the_maneuver_and_the_map_go_in_together_or_not_at_all(monkeypatch):
  # upstream K-model 847ab1d: the model never sees half of its nav inputs
  monkeypatch.setattr(map_client.time, 'monotonic', lambda: 10.)
  image = np.full((256, 256), 7, np.uint8)
  model = NS(k_navigation=True, nav_map=True)

  def inputs(sm, eof=9.8, model=model):
    client = MapInput()
    client.client = FakeClient(image, int(eof * 1e9), 3)
    return client.nav_inputs(model, sm)

  vector, nav_map = inputs(FakeSM())
  assert vector[0, 10] == 1 and (nav_map == 7).all()
  assert inputs(FakeSM(), eof=8.4) == (None, None)  # the map stopped, the guidance goes on
  assert inputs(FakeSM(age=1.6)) == (None, None)  # the guidance stopped, the map goes on
  assert inputs(FakeSM(valid=False)) == (None, None)
  vector, nav_map = inputs(FakeSM(), model=NS(k_navigation=True, nav_map=False))
  assert vector[0, 10] == 1 and nav_map is None  # a model that has no map input
  assert inputs(FakeSM(), model=NS(k_navigation=False, nav_map=False)) == (None, None)  # every other model
