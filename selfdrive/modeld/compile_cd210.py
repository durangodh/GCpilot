"""Compile the CD210 driving model (Options panel: Driving model) into a TinyJit artifact with its temporal queues.

CD210 takes two road / wide frames 0.2 s apart (img / big_img, 12 channels each), the last 24 hidden states at 5 Hz
(features_buffer) and the desire pulses of the last 5 s (desire_pulse, the max of each 0.2 s), as the reference fork
builds them (its compile_modeld.py make_run_policy). Here the queues are inputs of the jit, kept on the GPU between
runs, and the frames come from the driving model's own warp (new_img: road, wide). The previous hidden state
(prev_feat) comes back from the host, as the reference does.

Run with the pinned runtime on the path (compile_driving.py): python compile_cd210.py <onnx> <output>
"""
import argparse
import math

import numpy as np
from tinygrad import Tensor, Device, TinyJit, Context, dtypes
from tinygrad.helpers import DEBUG
from tinygrad.nn.onnx import OnnxRunner
from examples.openpilot.helpers import allocate_inputs, dump_pickle, load_pickle, benchmark
from examples.openpilot.compile_onnx import onnx_metadata

FRAME_SKIP = 4  # model runs at 20 Hz, its temporal context at 5 Hz
STATE_QUEUES = ('img_q', 'big_img_q', 'feat_q', 'desire_q')


def input_specs(shapes):
  img, fb, dp = shapes['img'], shapes['features_buffer'], shapes['desire_pulse']
  frames = img[1] // 6
  feat_dim = math.prod(fb[2:])
  dev = Device.DEFAULT
  return {
    'new_img': ((2, 6, img[2], img[3]), 'uint8', dev),
    'img_q': ((FRAME_SKIP * (frames - 1) + 1, 6, img[2], img[3]), 'uint8', dev),
    'big_img_q': ((FRAME_SKIP * (frames - 1) + 1, 6, img[2], img[3]), 'uint8', dev),
    'feat_q': ((FRAME_SKIP * fb[1], fb[0], feat_dim), 'float32', dev),
    'desire_q': ((FRAME_SKIP * dp[1], dp[0], dp[2]), 'float32', dev),
    'desire': ((dp[2],), 'float32', dev),
    'traffic_convention': (tuple(shapes['traffic_convention']), 'float32', dev),
    'action_t': (tuple(shapes['action_t']), 'float32', dev),
    'prev_feat': ((fb[0], feat_dim), 'float32', dev),
  }


def make_run(runner):
  spec = runner.graph_inputs
  shapes = {k: v.shape for k, v in spec.items()}

  def shift(queue, value):
    queue.assign(queue[1:].cat(value, dim=0).contiguous())
    return queue

  def run(output_buffers, new_img, img_q, big_img_q, feat_q, desire_q, desire, traffic_convention, action_t, prev_feat):
    img_q, big_img_q = shift(img_q, new_img[0:1]), shift(big_img_q, new_img[1:2])
    desire_q = shift(desire_q, desire.reshape(1, 1, -1))
    feat_q = shift(feat_q, prev_feat.reshape(1, 1, -1))
    inputs = {
      'img': img_q[::FRAME_SKIP].contiguous().flatten(0, 1).unsqueeze(0),
      'big_img': big_img_q[::FRAME_SKIP].contiguous().flatten(0, 1).unsqueeze(0),
      'desire_pulse': desire_q.reshape(-1, FRAME_SKIP, *desire_q.shape[1:]).max(1).flatten(0, 1).unsqueeze(0),
      'features_buffer': feat_q[::FRAME_SKIP].contiguous().flatten(0, 1).unsqueeze(0).reshape(shapes['features_buffer']),
      'traffic_convention': traffic_convention,
      'action_t': action_t,
    }
    inputs = {k: v.cast(spec[k].dtype) if v.dtype != spec[k].dtype else v for k, v in inputs.items()}
    out = next(iter(runner(inputs).values())).cast(dtypes.float32)
    Tensor.realize(output_buffers['outputs'].assign(out), img_q, big_img_q, desire_q, feat_q)
  return run


def run_sequence(run, specs, output_specs, seed, steps=3):
  """fresh queues, then `steps` runs with random frames / host inputs: the outputs of each run"""
  rng = np.random.default_rng(seed)
  queues = allocate_inputs({k: specs[k] for k in STATE_QUEUES})
  outputs = []
  for _ in range(steps):
    def initialize(arrays):
      for name, value in arrays.items():
        value[...] = rng.integers(0, 256, value.shape, dtype=np.uint8) if value.dtype == np.uint8 else rng.standard_normal(value.shape)
    host = allocate_inputs({k: v for k, v in specs.items() if k not in STATE_QUEUES}, initialize)
    outputs.append(benchmark(run, output_buffers=allocate_inputs(output_specs), **queues, **host))
  return outputs


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('onnx')
  parser.add_argument('output')
  args = parser.parse_args()

  runner = OnnxRunner(args.onnx)
  properties, output_shapes = onnx_metadata(args.onnx)
  shapes = {k: v.shape for k, v in runner.graph_inputs.items()}
  metadata = {'metadata': properties, 'input_shapes': shapes, 'output_shapes': output_shapes, 'frame_skip': FRAME_SKIP}
  specs = input_specs(shapes)
  output_specs = {'outputs': ((1, output_shapes['outputs'][1]), 'float32', Device.DEFAULT)}

  run = TinyJit(make_run(runner), prune=True)
  with Context(DEBUG=max(DEBUG.value, 1)):
    expected = run_sequence(run, specs, output_specs, 42)  # the 2nd run captures, the 3rd replays
  np.testing.assert_equal(run_sequence(run, specs, output_specs, 42), expected)
  with np.testing.assert_raises(AssertionError):
    np.testing.assert_equal(run_sequence(run, specs, output_specs, 43), expected)

  dump_pickle({'metadata': metadata, 'run': run, 'input_specs': specs, 'output_specs': output_specs}, args.output)
  loaded = load_pickle(args.output, out_of_band=True)
  np.testing.assert_equal(run_sequence(loaded['run'], specs, output_specs, 42), expected)
