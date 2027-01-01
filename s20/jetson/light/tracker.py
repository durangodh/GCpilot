"""The recognition of traffic lights (lib.rs and the files beside it, the reference's), with OpenCV for the picture work.

libsignal_tracker.so is made from them for the Jetson with Rust 1.97, no other parts:
  rustc --edition 2021 --crate-type cdylib -C opt-level=3 -C panic=abort -C strip=symbols --target aarch64-unknown-linux-gnu \\
    -C linker=aarch64-linux-gnu-gcc --remap-path-prefix $PWD=. lib.rs -o libsignal_tracker.so"""
import ctypes as ct
import json
import math
import weakref
from pathlib import Path

import cv2
import numpy as np

LIBRARY = Path(__file__).resolve().parent / 'libsignal_tracker.so'
# day cores, robust tracking, verified lamps, red comes back after a bump, green sooner, dim green; not: conservative green (4)
OPTIONS = 1 | 2 | 8 | 16 | 32 | 64
ALLOW_GREEN, STOPPED = 1, 2

_PTR = ct.c_void_p
_CV = ct.CFUNCTYPE(ct.c_int, ct.c_int, ct.POINTER(ct.c_int32), _PTR, _PTR, _PTR, _PTR)


def _view(addr, w, h, depth=1):
  a = np.frombuffer((ct.c_ubyte * (w * h * depth)).from_address(addr), np.uint8)
  return a.reshape(h, w, depth) if depth > 1 else a.reshape(h, w)


def _crop(addr, stride, x, y, w, h):
  return _view(addr, stride, y + h)[y:, x:x + w]


def _copy(dst, a):
  assert a.flags.c_contiguous
  ct.memmove(dst, a.ctypes.data, a.nbytes)


def _kernel(op, p, a, b, out, aux):
  """the numbered calls of cv.rs"""
  if op == 0:
    _copy(out, cv2.cvtColor(_view(a, *p[:2], 3), cv2.COLOR_RGB2GRAY))
  elif op == 1:
    image = _crop(a, *p[:5])
    _copy(out, cv2.morphologyEx(image, cv2.MORPH_TOPHAT if p[5] else cv2.MORPH_CLOSE, np.ones((p[7], p[6]), np.uint8)))
  elif op == 2:
    mask = cv2.compare(_view(a, *p[:2]), p[2], cv2.CMP_LT)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if 0 < len(contours) <= p[3]:
      _copy(out, np.array([(*cv2.boundingRect(c), cv2.contourArea(c)) for c in contours], np.float64))
    return len(contours)
  elif op == 3:
    depth = cv2.CV_16U if p[2] else cv2.CV_32S
    n, ids, stats, centers = cv2.connectedComponentsWithStats(_view(a, *p[:2]), connectivity=8, ltype=depth)
    if 0 < n - 1 <= p[4]:
      _copy(out, np.column_stack((stats[1:], centers[1:])))
      if p[3]:
        _copy(aux, ids.astype(np.int32, copy=False))
    return n - 1
  elif op == 4:
    mask = np.pad((_crop(a, *p[:5]) > p[5]).astype(np.uint8), 1)
    _, radius, _, location = cv2.minMaxLoc(cv2.distanceTransform(mask, cv2.DIST_L2, 5))
    _copy(out, np.array([radius, *location], np.float64))
  elif op == 5:
    search, template = _crop(a, *p[:5]), _crop(b, p[0], *p[5:9])
    mask = None
    x, y, w, h = p[9:13]
    if w:
      mask = np.ones(template.shape, np.uint8)
      mask[y:y + h, x:x + w] = 0
    _copy(out, cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED, mask=mask))
  else:
    raise ValueError(op)
  return 0


class Tracker:
  """one stream of pictures; a new one for a new stream"""
  def __init__(self, path=LIBRARY, options=OPTIONS):
    lib = self.lib = ct.CDLL(str(path))
    lib.tracker_new.argtypes = [ct.c_uint32]
    lib.tracker_new.restype = _PTR
    lib.tracker_free.argtypes = [_PTR]
    lib.tracker_free.restype = None
    lib.tracker_process.argtypes = [_PTR, _CV, _PTR, ct.c_size_t, ct.c_int, ct.c_int, ct.c_double, ct.c_int]
    lib.tracker_process.restype = ct.c_char_p
    self.kernel = _CV(self.call)
    self.error = None
    self.handle = lib.tracker_new(options)
    weakref.finalize(self, lib.tracker_free, self.handle)

  def call(self, *args):
    try:
      return _kernel(*args)
    except BaseException as e:
      self.error = e
      return -1

  def process(self, rgb, timestamp, stopped=False):
    """rgb: height x width x 3 uint8. stopped: the car stands in D -> {'state', 'reason', 'tracks'}"""
    if not math.isfinite(timestamp) or rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[-1] != 3:
      raise ValueError('a picture and its time')
    rgb = np.ascontiguousarray(rgb)
    self.error = None
    result = self.lib.tracker_process(self.handle, self.kernel, rgb.ctypes.data, rgb.nbytes, rgb.shape[1], rgb.shape[0],
                                      timestamp, ALLOW_GREEN | (STOPPED if stopped else 0))
    if not result:
      raise ValueError('the picture was not worked out') from self.error
    return json.loads(result)
