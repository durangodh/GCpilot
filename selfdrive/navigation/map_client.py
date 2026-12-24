"""The reference's map_client for the K-model Nav: the route map from mapsd (VisionIPC), nonblocking. A model without
the map input does no map work."""
import time

import numpy as np

from openpilot.selfdrive.navigation.odin import encode_nav_instruction

NAV_STALE_TIMEOUT = 1.5  # s, upstream K-model's, for the maneuver and the map


class MapInput:
  def __init__(self):
    self.client = None
    self.retry_at = 0.
    self.image = None
    self.image_time = 0.
    self.route_time = 0

  def nav_inputs(self, model, sm):
    """-> (the next maneuver's vector, the map image) for this frame. Upstream K-model (847ab1d): when either is stale
    or invalid both are dropped, so the model never sees half of its nav inputs."""
    nav_fresh = sm.valid['navInstruction'] and 0 <= time.monotonic() - sm.recv_time['navInstruction'] <= NAV_STALE_TIMEOUT
    nav_map = self.update(model, nav_fresh)
    if not model.k_navigation or not nav_fresh or (model.nav_map and nav_map is None):
      return None, nav_map
    ni = sm['navInstruction']
    return encode_nav_instruction(ni.maneuverType, ni.maneuverModifier, float(ni.maneuverDistance),
                                  distance_mode='log1p', include_destination=True), nav_map

  def update(self, model, nav_fresh: bool):
    """-> the 256x256 map image for this frame, None: no map (the model gets zeros, as the reference)"""
    if not getattr(model, 'nav_map', False):
      self.image = None
      return None
    now = time.monotonic()
    if self.client is None:
      from msgq.visionipc import VisionIpcClient, VisionStreamType
      self.client = VisionIpcClient('mapsd', VisionStreamType.VISION_STREAM_MAP, True)
    if not self.client.is_connected() and now >= self.retry_at:
      self.client.connect(False)
      self.retry_at = now + 1.
    if self.client.is_connected():
      buf = self.client.recv(0)
      if buf is not None:
        self.image = None
        if (buf.width, buf.height) == (256, 256) and len(buf.data) >= 65536:
          self.image = np.frombuffer(buf.data, np.uint8, count=65536).reshape(256, 256).copy()
          self.image_time = int(self.client.timestamp_eof) * 1e-9
          self.route_time = self.client.timestamp_sof
    # the reference: with fresh guidance, a map drawn for a route (here mapsd's route id, nonzero
    # while the nav app has a route; the reference matches it to navRoute)
    if nav_fresh and self.image is not None and 0 <= now - self.image_time <= NAV_STALE_TIMEOUT and self.route_time != 0:
      return self.image
    return None
