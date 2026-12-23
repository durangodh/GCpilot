#!/usr/bin/env python3
"""Compares two builds of one driving model on this phone's GPU: the same inputs, run in turns.

  python3 -m openpilot.selfdrive.modeld.gpu_compare <base.pkl> <other.pkl>

Prints one JSON line: base_ms / other_ms (the fastest of the rounds: another model may be driving on the GPU meanwhile),
error (the largest relative difference of an output to the base's) and steady (every round gave the same bits). model_prep.py
keeps the other build only when it is faster, steady and gives the base's results.
"""
import json
import sys
import time

import numpy as np

ROUNDS = 25
PAUSE_S = 0.06  # leaves the GPU to the model that drives


def relative_error(expected, actual):
  expected, actual = expected.astype(np.float64), actual.astype(np.float64)
  if not (np.isfinite(expected).all() and np.isfinite(actual).all()):
    return float('inf')
  return float(np.linalg.norm(actual - expected) / max(np.linalg.norm(expected), 1e-6))


def compare(base, other, rounds=ROUNDS, pause=PAUSE_S):
  """base and other: () -> (milliseconds, {output: array})"""
  first, best, steady = {}, {}, True
  for _ in range(rounds):
    for name, run in (('base', base), ('other', other)):
      ms, outputs = run()
      best[name] = min(ms, best.get(name, float('inf')))
      if name not in first:
        first[name] = outputs
      steady = steady and all(np.array_equal(value, first[name][key], equal_nan=True) for key, value in outputs.items())
      time.sleep(pause)
  error = max(relative_error(value, first['other'][key]) for key, value in first['base'].items())
  return dict(base_ms=round(best['base'], 2), other_ms=round(best['other'], 2), error=error, steady=bool(steady))


def load(path):
  from openpilot.selfdrive.modeld.runners import tinygrad_setup  # noqa: F401  (the pinned runtime first)
  from tinygrad import Device, Tensor
  from tinygrad.engine.realize import lower_and_compile
  from examples.openpilot.helpers import load_pickle
  artifact = load_pickle(path, out_of_band=True)
  run_model = artifact['run']
  run_model.captured._linear = lower_and_compile(run_model.captured._linear)
  rng = np.random.default_rng(0)
  inputs = {}
  for name, (shape, dtype, device) in artifact['input_specs'].items():
    dtype = np.dtype(dtype)
    value = rng.integers(0, 256, shape) if dtype == np.uint8 else rng.standard_normal(shape) * 0.5 if dtype.kind == 'f' else np.zeros(shape)
    inputs[name] = Tensor(value.astype(dtype), device=device).realize()
  outputs = {name: Tensor(np.zeros(shape, dtype=dtype), device=device).realize()
             for name, (shape, dtype, device) in artifact['output_specs'].items()}

  def run():
    Device.default.synchronize()
    start = time.perf_counter()
    run_model(output_buffers=outputs, **inputs)
    Device.default.synchronize()
    ms = (time.perf_counter() - start) * 1e3
    return ms, {name: value.numpy().copy() for name, value in outputs.items()}
  return run


if __name__ == '__main__':
  base, other = load(sys.argv[1]), load(sys.argv[2])
  for warmup in (base, other):
    warmup()
  print(json.dumps(compare(base, other)))
