#!/usr/bin/env python3
"""The reference's mapsd on the phone ROM: the K-model Nav's 256x256 route map (selfdrive/navigation/renderer.py, the
reference's), published on VisionIPC 'mapsd' VISION_STREAM_MAP for modeld.

The reference's loop, fed by what the phone has: the route and the position from the nav app (Naver / TMAP through
s20navid: s20navi_route.json, read with NavigationRouteData), the guidance freshness from the same state, and Mapbox
Streets tiles with the MapboxToken key. The reference draws only for an external nav model; here the map is drawn
while the K-model Nav drives (DrivingModelActive), black otherwise.
"""
import os
import time
from dataclasses import dataclass

import numpy as np

from openpilot.selfdrive.modeld import driving_models
from openpilot.selfdrive.navigation.renderer import SIZE, MapRenderer, Position
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW, RouteTracker

NAV_MODEL = 'kmodel_nav'
MAP_RETRY_MIN_SECONDS = 2.
MAP_RETRY_MAX_SECONDS = 30.
MAP_RESET_AFTER_FAILURES = 5
TILE_CACHE = '/data/map_tiles'
VEHICLE_STALE_S = 2.


@dataclass(frozen=True)
class Gps:
  latitude: float
  longitude: float
  speed: float  # m/s
  time: float  # monotonic


def map_retry_policy(exc: BaseException, failures: int) -> tuple[float, bool]:
  """the reference's: (retry delay, discard renderer) after the failures-th consecutive map failure; the tile cache
  is kept across network errors"""
  delay = min(MAP_RETRY_MAX_SECONDS, MAP_RETRY_MIN_SECONDS * 2 ** min(4, max(0, failures - 1)))
  reset = not isinstance(exc, OSError) or failures >= MAP_RESET_AFTER_FAILURES
  return delay, reset


def render_interval(cpu_seconds):
  # the reference's: at most 10 Hz / approximately 10% of one CPU
  return max(.1, cpu_seconds * 10)


def route_points(route) -> np.ndarray:
  """the nav app's route polyline as (longitude, latitude) rows; the whole route, else the near window"""
  if not isinstance(route, dict):
    return np.empty((0, 2))
  for key in ('polyline', 'polyline_near'):
    raw = route.get(key)
    if isinstance(raw, list) and len(raw) >= 2:
      points = []
      for p in raw:
        if not isinstance(p, dict):
          continue
        lat, lon = p.get('lat', p.get('latitude')), p.get('lon', p.get('lng', p.get('longitude')))
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
          points.append((float(lon), float(lat)))
      if len(points) >= 2:
        return np.array(points, dtype=np.float64)
  return np.empty((0, 2))


def vehicle_position(state, root, now_wall, now) -> Gps | None:
  """the nav app's vehicle position while it is fresh"""
  vehicle = state.get('vehicle') if isinstance(state, dict) else None
  if not isinstance(vehicle, dict) or not state.get('route_fresh'):
    return None
  lat, lon = vehicle.get('lat'), vehicle.get('lon')
  if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
    return None
  updated_ms = ((root or {}).get('stream_updated_at_ms') or {}).get('vehicle')
  age = now_wall - updated_ms / 1000. if isinstance(updated_ms, (int, float)) else 0.
  if not -5. <= age <= VEHICLE_STALE_S:
    return None
  speed = vehicle.get('speed_kph')
  speed = float(speed) / 3.6 if isinstance(speed, (int, float)) and speed > 0 else 0.
  return Gps(float(lat), float(lon), speed, now - max(0., age))


class RouteIds:
  """a new nonzero id whenever the nav app's route changes (the reference's navRoute carrotRouteId)"""
  def __init__(self):
    self.key, self.id = None, 0

  def update(self, route: np.ndarray) -> int:
    key = (len(route), tuple(route[0]), tuple(route[-1])) if len(route) else None
    if key != self.key:
      self.key = key
      self.id = (self.id % 0x7fffffff) + 1 if key is not None else 0
    return self.id


def main():
  import cereal.messaging as messaging
  from openpilot.common.params import Params
  from msgq.visionipc import VisionIpcServer, VisionStreamType
  from openpilot.common.realtime import Ratekeeper
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.navigation.mapbox_tiles import CACHE_DIR_ENV, MapboxTiles
  from s20.glb.navigation_route import NavigationRouteData

  # the reference: auxiliary work shares only the little cores, at a low priority
  if hasattr(os, 'sched_setaffinity'):
    os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    allowed = os.sched_getaffinity(0) & {0, 1, 2, 3}
    if allowed:
      os.sched_setaffinity(0, allowed)
    os.nice(15)
  os.environ.setdefault(CACHE_DIR_ENV, TILE_CACHE if os.path.isdir('/data') else '')
  sm = messaging.SubMaster(['navInstruction'])
  nav = NavigationRouteData()
  server = VisionIpcServer('mapsd')
  server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, SIZE, SIZE, SIZE * SIZE, SIZE, SIZE * SIZE)
  server.start_listener()
  params = Params()
  heading = driving_models.MODELS[NAV_MODEL].get('nav_heading_half_window', HEADING_HALF_WINDOW)
  ids = RouteIds()
  demand_checked, demand = 0., False
  mapbox_token = ''
  rk = Ratekeeper(10., print_delay_threshold=None)
  route, tracker, archive, renderer = np.empty((0, 2)), None, None, None
  retry_at = next_render = 0.
  map_failures = 0
  was_ready = False
  route_id = 0
  image = np.zeros((SIZE, SIZE), np.uint8)
  try:
    while True:
      sm.update(0)
      now = time.monotonic()
      try:
        state = nav.update()
      except Exception:
        state = {}
      state = state if isinstance(state, dict) else {}
      points = route_points(state.get('route')) if state.get('route_fresh') else np.empty((0, 2))
      new_id = ids.update(points)
      if new_id != route_id:
        route_id, route = new_id, points
        tracker = RouteTracker(route, heading) if route_id and 2 <= len(route) <= 4096 and np.isfinite(route).all() else None
        next_render = 0.
      gps = vehicle_position(state, getattr(nav, 'cached_root', None), time.time(), now)
      fresh_tbt = sm.valid['navInstruction'] and 0 <= now - sm.recv_time['navInstruction'] < 2.
      if now >= demand_checked:
        demand = params.get('DrivingModelActive') == NAV_MODEL
        token = params.get('MapboxToken') or ''
        token = (token.decode('utf-8', errors='ignore') if isinstance(token, bytes) else token).strip()
        if token != mapbox_token:
          if archive is not None:
            archive.close()
          archive = renderer = None
          map_failures = 0
          retry_at = next_render = 0.
          mapbox_token = token
        demand_checked = now + 1.
      # the reference: navigation without a usable position / instruction publishes black at once
      ready = demand and bool(mapbox_token) and tracker is not None and gps is not None and fresh_tbt
      if now >= next_render or (was_ready and not ready):
        started, cpu_started = time.monotonic(), time.process_time()
        image.fill(0)
        valid = False
        try:
          if ready and now >= retry_at:
            if renderer is None:
              archive = MapboxTiles(mapbox_token)
              renderer = MapRenderer(archive)
            advance = gps.speed * max(0., now - gps.time)
            pose = tracker.update_pose(gps.longitude, gps.latitude, advance)
            # Fetch only the current view; do not prefetch a whole country/route.
            result = renderer.render(Position(pose[1], pose[0], pose[2]), route) if pose is not None else None
            valid = result is not None and result.valid
            if valid:
              image = result.image
              map_failures = 0
        except (OSError, ValueError, RuntimeError) as exc:
          map_failures += 1
          delay, reset = map_retry_policy(exc, map_failures)
          cloudlog.warning(f'mapsd: map unavailable ({type(exc).__name__}); '
                           f'retry in {delay:.0f} seconds, failures={map_failures}, reset={reset}')
          if reset:
            if archive is not None:
              archive.close()
            archive = renderer = None
          retry_at = time.monotonic() + delay
        finished = time.monotonic()
        if finished - started >= .5:
          image.fill(0)
          valid = False
        cpu = time.process_time() - cpu_started
        next_render = finished + (render_interval(cpu) if valid else max(1., render_interval(cpu)))
        # the reference: timestamped at the render's start, so a slow tile request does not look fresh
        server.send(VisionStreamType.VISION_STREAM_MAP, image.tobytes(), rk.frame, route_id, int(started * 1e9))
      was_ready = ready
      rk.keep_time()
  finally:
    if archive is not None:
      archive.close()


if __name__ == '__main__':
  main()
