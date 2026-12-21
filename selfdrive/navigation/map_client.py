"""The reference's map_client for the K-model Nav: the route map from mapsd (VisionIPC), nonblocking. A model without
the map input does no map work."""
import time

import numpy as np


class MapInput:
  def __init__(self):
    self.client = None
    self.retry_at = 0.
    self.image = None
    self.image_time = 0.
    self.route_time = 0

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
    # the reference: with fresh guidance, a map under 0.5 s old drawn for a route (here mapsd's route id, nonzero
    # while the nav app has a route; the reference matches it to navRoute)
    if nav_fresh and self.image is not None and 0 <= now - self.image_time < .5 and self.route_time != 0:
      return self.image
    return None
