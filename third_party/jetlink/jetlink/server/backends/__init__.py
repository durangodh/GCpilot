"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of jetlink and is licensed under the MIT License.
See the LICENSE file in the root directory for more details.

Which runtime runs the model: here only TensorRT, on the Jetson (upstream also has onnxruntime and tinygrad).
Imported only when chosen, never here: the tests import the server on machines without it.
"""
from __future__ import annotations

from jetlink.server.backends.base import Backend

NAMES = ('trt',)


def select(name: str = 'trt', device: str = 'auto') -> Backend:
  if name != 'trt':
    raise ValueError(f"unknown backend {name!r}; one of {NAMES}")
  from jetlink.server.backends.trt import TrtBackend
  return TrtBackend(device)
