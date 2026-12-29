#!/usr/bin/env python3
"""How cars/part*.onnx were made, on a PC with onnx and onnxconverter-common:
    python3 make_network.py yolox_tiny.onnx lights_head.npz cars
yolox_tiny.onnx is that of the YOLOX release 0.1.1rc0 (Megvii, Apache-2.0, sha256 427cc366d34e27ff...). The weights are
the same, in half precision. It takes the camera's Y, U and V instead of B, G and R, a picture of 640 x 384, and tells
only of what is on a road: a person, a bicycle, a car, a motorcycle, a bus and a truck. A small head of our own (lights_head.npz, train_lights.py) is
set on its finest layer, which finds Korean traffic lights: the network itself sees few of them. It is cut into four parts of
about the same work: cars_server.py runs one of them each time the driving model has finished a picture, so none is
long enough to be in the way of its next one. Every type is written out, as TensorRT 11 wants it."""
import sys
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from onnxconverter_common import float16

WIDE, HIGH, PARTS = 640, 384, 4
LIGHTS_PART = 2  # the third part, which makes FINEST


def adapt(model):
  graph = model.graph
  picture, told = graph.input[0].name, graph.output[0].name
  color = np.array([[1.164, 2.018, 0.], [1.164, -.391, -.813], [1.164, 0., 1.596]], np.float32)  # BT.601 to B, G, R 0..255
  # in half precision 255 * 2.018 + 277 is exact enough: a step is 0.25 there
  graph.initializer.extend([
    numpy_helper.from_array(color.reshape(3, 3, 1, 1), "color"),
    numpy_helper.from_array(-color @ np.array([16, 128, 128], np.float32), "color_zero"),
    numpy_helper.from_array(np.array([0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12], np.int64), "kinds"),  # place, size, any, kinds
  ])
  graph.node.insert(0, helper.make_node("Conv", ["yuv", "color", "color_zero"], [picture], "color", kernel_shape=[1, 1]))
  graph.node.append(helper.make_node("Gather", [told, "kinds"], ["found"], "found", axis=2))
  del graph.input[:], graph.output[:], graph.value_info[:]
  places = sum(WIDE // step * (HIGH // step) for step in (8, 16, 32))
  graph.input.append(helper.make_tensor_value_info("yuv", TensorProto.FLOAT, [1, 3, HIGH, WIDE]))
  graph.output.append(helper.make_tensor_value_info("found", TensorProto.FLOAT, [1, places, 11]))
  return onnx.shape_inference.infer_shapes(model)


FINEST = "720"  # YOLOX-tiny's layer of 8 pixels a cell, 96 channels


def add_lights(model, head):
  """three small convolutions on FINEST; "lights": 9 x HIGH / 8 x WIDE / 8, as lights.py reads it"""
  graph, w = model.graph, np.load(head)
  tensors = {"mean": w["mu"].reshape(1, -1, 1, 1), "scale": (1 / w["sd"]).reshape(1, -1, 1, 1), "a": w["a"], "ab": w["ab"],
             "b": w["b"], "bb": w["bb"], "c": w["c"], "cb": w["cb"], "d": w["d"][:9], "db": w["db"][:9]}
  graph.initializer.extend(numpy_helper.from_array(v.astype(np.float32), f"lights_{k}") for k, v in tensors.items())
  nodes = [helper.make_node("Sub", [FINEST, "lights_mean"], ["lights_0"]), helper.make_node("Mul", ["lights_0", "lights_scale"], ["lights_x"])]
  for name, size, out in (("a", 1, "lights_1"), ("b", 3, "lights_2"), ("c", 3, "lights_3"), ("d", 1, "lights")):
    came = nodes[-1].output[0]
    nodes.append(helper.make_node("Conv", [came, f"lights_{name}", f"lights_{name}b"], [out if name == "d" else f"{out}c"],
                                  kernel_shape=[size, size], pads=[size // 2] * 4))
    if name != "d":
      nodes += [helper.make_node("Sigmoid", [f"{out}c"], [f"{out}s"]), helper.make_node("Mul", [f"{out}c", f"{out}s"], [f"{out}m"])]
    if name == "c":
      nodes.append(helper.make_node("Add", ["lights_2m", "lights_3m"], ["lights_4"]))
  at = 1 + next(i for i, node in enumerate(graph.node) if FINEST in node.output)
  for i, node in enumerate(nodes):
    graph.node.insert(at + i, node)
  graph.output.append(helper.make_tensor_value_info("lights", TensorProto.FLOAT, [1, 9, HIGH // 8, WIDE // 8]))
  return onnx.shape_inference.infer_shapes(model)


def cuts(model):
  """the tensors that go from one part to the next, where the work is divided evenly and few are needed"""
  graph = model.graph
  constant = {one.name: list(one.dims) for one in graph.initializer}
  shape = {v.name: [d.dim_value for d in v.type.tensor_type.shape.dim] for v in [*graph.value_info, *graph.output]}
  last = {name: i for i, node in enumerate(graph.node) for name in node.input if name not in constant}
  work, live, done, places = 0, set(), [], []
  for i, node in enumerate(graph.node):
    if node.op_type == "Conv":
      kernel, out = constant[node.input[1]], shape[node.output[0]]
      work += int(np.prod(kernel)) * out[2] * out[3]
    live = {name for name in live | set(node.output) if last.get(name, -1) > i}
    done.append(work)
    places.append(sorted(live))
  ends = []
  for part in range(1, PARTS):
    wanted = work * part / PARTS
    # of the places that few tensors cross, the one nearest to the wanted share
    i = min((i for i in range(len(done)) if len(places[i]) <= 5), key=lambda i: (round(abs(done[i] - wanted) / work, 3), len(places[i])))
    ends.append(places[i])
    print(f"part {part} ends at {done[i] / work:.0%} with {places[i]}")
  return ends


def main(source, head, folder):
  model = add_lights(adapt(onnx.load(source)), head)
  between = cuts(model)
  half = float16.convert_float_to_float16(model, keep_io_types=True)
  half = onnx.shape_inference.infer_shapes(half)
  half.producer_name = "YOLOX-tiny (Megvii, Apache-2.0), changed: s20/jetson/make_network.py"
  onnx.checker.check_model(half)
  steps = [["yuv"], *between, ["found"]]
  extract = onnx.utils.Extractor(half)
  for i in range(PARTS):

    ends = [*steps[i + 1], *(["lights"] if i == LIGHTS_PART else [])]
    part = extract.extract_model(steps[i], ends)
    onnx.checker.check_model(part, full_check=True)
    (Path(folder) / f"part{i + 1}.onnx").write_bytes(part.SerializeToString())


if __name__ == "__main__":
  main(sys.argv[1], sys.argv[2], sys.argv[3])
