"""The reference Params API (get_int / get_float / put_int ...) over this ROM's typed params."""
from openpilot.common.params import Params


class RefParams:
  def __init__(self):
    self.params = Params()

  def get_int(self, key):
    try:
      return int(self.params.get(key, return_default=True) or 0)
    except (TypeError, ValueError):
      return 0

  def get_float(self, key):
    try:
      return float(self.params.get(key, return_default=True) or 0)
    except (TypeError, ValueError):
      return 0.0

  def get_bool(self, key):
    return bool(self.params.get(key, return_default=True))

  def put_int(self, key, value):
    self.params.put(key, int(value))

  def put_int_nonblocking(self, key, value):
    self.params.put_nonblocking(key, int(value))
