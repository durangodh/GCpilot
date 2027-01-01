"""The road picture as the recognition's camera would show it (s20/jetson/light/wire.py): the same field of view, hence the same size of a
light in it. Where this camera does not reach, its edge goes on."""
import ctypes as ct
from pathlib import Path

import numpy as np

from s20.jetson.light.wire import FOCAL, HEIGHT, PICTURE, ROWS, WIDTH

LIBRARY = Path(__file__).resolve().parent / 'libsignal_cut.so'
TAPS = 3  # cut.c's


def spans(n, scale, start, limit):
  """what each of n new pixels covers of the old ones, scale old ones wide from start on -> the first TAPS of them, their weights in 1/256"""
  left = start + scale * np.arange(n)
  first = np.floor(left).astype(np.int64)
  index = first[:, None] + np.arange(TAPS)
  cover = np.clip(np.minimum(index + 1, left[:, None] + scale) - np.maximum(index, left[:, None]), 0., None)
  weight = np.round(cover / cover.sum(1, keepdims=True) * 256).astype(np.int64)
  weight[np.arange(n), weight.argmax(1)] += 256 - weight.sum(1)
  return np.ascontiguousarray(np.clip(index, 0, limit - 1), np.int32), np.ascontiguousarray(weight, np.uint16)


class Cutter:
  def __init__(self, width, height, focal, library=LIBRARY):
    self.size, self.focal = (width, height), focal
    scale = focal / FOCAL
    if not 0.9 <= scale <= TAPS - 1 or width % 2 or height % 2:
      raise ValueError(f'a road camera of {width}x{height}, {focal:.0f} px')
    # both cameras look along the middle of their pictures
    x, y = width / 2 - WIDTH / 2 * scale, height / 2 - HEIGHT / 2 * scale
    self.luma = (*spans(ROWS, scale, y, height), *spans(WIDTH, scale, x, width))
    self.chroma = (*spans(ROWS // 2, scale, y / 2, height // 2), *spans(WIDTH // 2, scale, x / 2, width // 2))
    self.line = np.empty(width, np.uint16)
    self.out = np.empty(PICTURE, np.uint8)
    self.cut_plane = ct.CDLL(str(library)).cut_plane
    self.cut_plane.restype = None
    self.cut_plane.argtypes = [ct.c_void_p, *[ct.c_int] * 3, ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_void_p, ct.c_int,
                               ct.c_void_p, ct.c_void_p]

  def plane(self, data, stride, channels, tables, out):
    row, row_weight, column, column_weight = tables
    self.cut_plane(data.ctypes.data, stride, self.size[0] // channels, channels, row.ctypes.data, row_weight.ctypes.data, len(row),
                   column.ctypes.data, column_weight.ctypes.data, len(column), self.line.ctypes.data, out.ctypes.data)

  def cut(self, data, stride, uv_offset):
    """data: an NV12 picture -> the NV12 picture that is sent, until the next one"""
    width, height = self.size
    if stride < width or uv_offset < stride * height or data.size < uv_offset + stride * (height // 2 - 1) + width:
      raise ValueError('not this picture')
    self.plane(data, stride, 1, self.luma, self.out)
    self.plane(data[uv_offset:], stride, 2, self.chroma, self.out[WIDTH * ROWS:])
    return self.out
