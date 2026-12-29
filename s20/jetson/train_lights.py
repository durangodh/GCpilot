#!/usr/bin/env python3
"""How cars/lights_head.npz (finds Korean traffic lights, make_network.py sets it on YOLOX-tiny) and cars/lamps.npz (reads
which lamps are lit, lights.py) were made, on a PC without a GPU, in about an hour, with jax, optax, onnx, onnxruntime, Pillow:
    train_lights.py features yolox_tiny.onnx DATA work    what the network's finest layer sees in the pictures
    train_lights.py lamps DATA work                       -> work/lamps.npz
    train_lights.py head work                             -> work/lights_head.npz
DATA: the "RoadCam" pictures of Korean roads, 640 x 384, with labels as YOLO has them (0 vehicle, 1 red, 2 yellow, 3 green, 4
green with the left arrow), https://huggingface.co/datasets/ggamm/korean-traffic-c_l2, published there under the Apache
License 2.0: images/train, images/val, labels/train, labels/val. No picture of it is kept here."""
import glob
import os
import pickle
import random
import sys
from multiprocessing import Pool

import numpy as np

WIDE, HIGH, STEP = 640, 384, 8
ROWS, COLS = HIGH // STEP, WIDE // STEP
CUT_W, CUT_H = 48, 20


def labels_of(path):
  out = []
  with open(path.replace("images", "labels")[:-3] + "txt") as f:
    for line in f:
      kind, x, y, w, h = map(float, line.split()[:5])
      if kind > 0:
        out.append((int(kind) - 1, x * WIDE, y * HIGH, w * WIDE, h * HIGH))
  return np.array(out, np.float32).reshape(-1, 5)


# ---------- what the network sees ----------

def _open(trunk):
  global TRUNK
  import onnxruntime
  options = onnxruntime.SessionOptions()
  options.intra_op_num_threads = 1
  TRUNK = onnxruntime.InferenceSession(trunk, options)


def _look(job):
  """seed < 0: as it is; else larger or smaller, lighter or darker"""
  from PIL import Image
  path, seed = job
  r, image, found = random.Random(seed), Image.open(path).convert("RGB"), labels_of(path)
  if seed >= 0:
    z, cx, cy = r.choice([.75, 1., 1.25, 1.6, 2., 2.4]), 320, 150
    if len(found):
      one = found[r.randrange(len(found))]
      cx, cy = one[1] + r.uniform(-60, 60), one[2] + r.uniform(-20, 80)
    w, h = WIDE / z, HIGH / z
    if z > 1:
      x0, y0 = min(max(cx - w * r.uniform(.3, .7), 0), WIDE - w), min(max(cy - h * r.uniform(.15, .7), 0), HIGH - h)
    else:
      x0, y0 = (WIDE - w) * r.random(), (HIGH - h) * r.random()
    image = image.transform((WIDE, HIGH), Image.Transform.EXTENT, (x0, y0, x0 + w, y0 + h), Image.Resampling.BICUBIC, fillcolor=(114, 114, 114))
    found[:, 1], found[:, 2] = (found[:, 1] - x0) * z, (found[:, 2] - y0) * z
    found[:, 3:] *= z
  a = np.asarray(image.convert("YCbCr"), np.float32).transpose(2, 0, 1).copy()
  a[0], a[1:] = a[0] * 219 / 255 + 16, (a[1:] - 128) * 224 / 255 + 128
  if seed >= 0:
    a[0] = np.clip((a[0] - 16) * r.uniform(.6, 1.15) + 16 + r.uniform(-8, 8), 16, 235)
    a[1:] = 128 + (a[1:] - 128) * r.uniform(.8, 1.25)
  found = found[(found[:, 1] > 4) & (found[:, 1] < WIDE - 4) & (found[:, 2] > 2) & (found[:, 2] < HIGH - 2)]
  return TRUNK.run(None, {"yuv": a[None]})[0][0].astype(np.float16), found


def features(network, data, work, many=13000, check=600):
  import onnx

  import make_network
  trunk = os.path.join(work, "trunk.onnx")
  model = make_network.adapt(onnx.load(network))
  onnx.save(onnx.utils.Extractor(model).extract_model(["yuv"], [make_network.FINEST]), trunk)
  random.seed(5)
  val, train = (sorted(glob.glob(os.path.join(data, "images", part, "*.jpg"))) for part in ("val", "train"))
  random.shuffle(train)
  kinds = {path: set(labels_of(path)[:, 0].astype(int)) for path in train}
  lit = [p for p in train if kinds[p]]
  rare, none = [p for p in lit if kinds[p] & {1, 3}], [p for p in train if not kinds[p]]
  jobs = [(p, i) for i, p in enumerate((lit + rare * 3 + none[:len(lit) // 4] + lit)[:many])]
  random.shuffle(jobs)
  for name, jobs_ in (("val", [(p, -1) for p in val[::len(val) // check][:check]]), ("train", jobs)):
    x, y = np.lib.format.open_memmap(os.path.join(work, name + ".npy"), "w+", np.float16, (len(jobs_), 96, ROWS, COLS)), []
    with Pool(None, _open, (trunk,)) as pool:
      for i, (seen, found) in enumerate(pool.imap(_look, jobs_, chunksize=8)):
        x[i] = seen
        y.append(found)
    with open(os.path.join(work, name + ".pkl"), "wb") as f:
      pickle.dump(y, f)


# ---------- the head that finds them ----------

def targets(found):
  """for each cell: is it in the middle of a light, does it count, what is lit, and the box"""
  gx, gy = np.meshgrid(np.arange(COLS) * STEP + STEP / 2, np.arange(ROWS) * STEP + STEP / 2)
  there, counts = np.zeros((ROWS, COLS), np.float32), np.ones((ROWS, COLS), np.float32)
  kind, box = np.zeros((ROWS, COLS), np.int8), np.zeros((ROWS, COLS, 4), np.float32)
  for k, x, y, w, h in sorted(found.tolist(), key=lambda one: -one[3] * one[4]):
    if w < 5:  # too small to ask for
      counts[(abs(gx - x) < 12) & (abs(gy - y) < 12)] = 0
      continue
    middle = (abs(gx - x) < max(4.5, w * .18)) & (abs(gy - y) < max(4.5, h * .3))
    counts[(abs(gx - x) < w / 2 + STEP) & (abs(gy - y) < h / 2 + STEP) & (there == 0) & ~middle] = 0
    counts[middle] = there[middle] = 1
    kind[middle] = int(k)
    box[middle] = np.stack([(gx - x) / STEP, (gy - y) / STEP, np.full_like(gx, np.log(w / 16)), np.full_like(gx, np.log(h / 8))], -1)[middle]
  return there, counts, kind, box


def head(work, epochs=7, batch=32):
  import jax
  import jax.numpy as jnp
  import optax
  seen = np.load(os.path.join(work, "train.npy"), mmap_mode="r")
  with open(os.path.join(work, "train.pkl"), "rb") as f:
    wanted = [targets(found) for found in pickle.load(f)]
  keys, some = jax.random.split(jax.random.PRNGKey(0), 4), seen[:200].astype(np.float32)

  def weights(key, *shape):
    return jax.random.normal(key, shape) * np.sqrt(2 / np.prod(shape[1:]))
  p = {"a": weights(keys[0], 64, 96, 1, 1), "ab": jnp.zeros(64), "b": weights(keys[1], 64, 64, 3, 3), "bb": jnp.zeros(64),
       "c": weights(keys[2], 64, 64, 3, 3), "cb": jnp.zeros(64), "d": weights(keys[3], 9, 64, 1, 1) * .1, "db": jnp.array([-4.6] + [0.] * 8),
       "mu": jnp.array(some.mean((0, 2, 3))), "sd": jnp.array(some.std((0, 2, 3)) + 1e-3)}

  def conv(x, w, b):
    return jax.lax.conv_general_dilated(x, w, (1, 1), "SAME", dimension_numbers=("NCHW", "OIHW", "NCHW")) + b[None, :, None, None]

  def net(p, x):
    x = (x - p["mu"][None, :, None, None]) / p["sd"][None, :, None, None]
    x = jax.nn.silu(conv(x, p["a"], p["ab"]))
    x = jax.nn.silu(conv(x, p["b"], p["bb"]))
    return conv(x + jax.nn.silu(conv(x, p["c"], p["cb"])), p["d"], p["db"])

  def loss(p, x, there, counts, kind, box):
    y = net(p, x).transpose(0, 2, 3, 1)
    sure, n = jax.nn.sigmoid(y[..., 0]), there.sum() + 1
    right = jnp.where(there > 0, sure, 1 - sure)
    find = (jnp.where(there > 0, .75, .25) * (1 - right) ** 2 * optax.sigmoid_binary_cross_entropy(y[..., 0], there) * counts).sum() / n
    lit = (optax.softmax_cross_entropy_with_integer_labels(y[..., 1:5], kind) * jnp.array([1., 2.5, .8, 2.])[kind] * there).sum() / n
    return 4 * find + .6 * lit + (optax.huber_loss(y[..., 5:9], box, delta=.3).sum(-1) * there).sum() / n
  steps = len(seen) // batch
  rule = optax.adamw(optax.cosine_onecycle_schedule(epochs * steps, 3e-3, .15), weight_decay=1e-3)
  state = rule.init(p)

  @jax.jit
  def step(p, state, *some):
    told, slope = jax.value_and_grad(loss)(p, *some)
    change, state = rule.update(slope, state, p)
    change["mu"], change["sd"] = change["mu"] * 0, change["sd"] * 0
    return optax.apply_updates(p, change), state, told
  order = np.random.default_rng(0)
  for epoch in range(epochs):
    mixed, told = order.permutation(len(seen)), []
    for i in range(steps):
      at = np.sort(mixed[i * batch:(i + 1) * batch])
      p, state, one = step(p, state, seen[at].astype(np.float32), *(np.stack([wanted[j][k] for j in at]) for k in range(4)))
      told.append(float(one))
    print(f"epoch {epoch + 1} of {epochs}: {np.mean(told):.3f}", flush=True)
  np.savez(os.path.join(work, "lights_head.npz"), **{k: np.asarray(v, np.float16 if k not in ("mu", "sd") else np.float32) for k, v in p.items()})


# ---------- the reader of the lamps ----------

def _cuts(job):
  """each light three times, as a found box may be off, and something else"""
  from PIL import Image
  path, seed = job
  r, image, found, out = random.Random(seed), Image.open(path).convert("RGB").convert("YCbCr"), labels_of(path), []

  def cut(x, y, w, h):
    return np.asarray(image.transform((CUT_W, CUT_H), Image.Transform.EXTENT, (x - w * .6, y - h * .7, x + w * .6, y + h * .7),
                                      Image.Resampling.BILINEAR), np.uint8)
  for k, x, y, w, h in found.tolist():
    if w >= 9:
      for _ in range(3):
        out.append((cut(x + w * r.gauss(0, .06), y + h * r.gauss(0, .1), w * r.uniform(.85, 1.2), h * r.uniform(.8, 1.3)), int(k)))
  w = r.uniform(12, 60)
  h, x, y = w * r.uniform(.3, .6), r.uniform(40, 600), r.uniform(20, 230)
  if all(abs(x - o[1]) > (w + o[3]) / 2 or abs(y - o[2]) > (h + o[4]) / 2 for o in found):
    out.append((cut(x, y, w, h), 4))
  return out


def lamps(data, work, epochs=14, batch=256):
  import jax
  import jax.numpy as jnp
  import optax
  with Pool() as pool:
    all_ = [one for some in pool.imap(_cuts, [(p, i) for i, p in enumerate(sorted(glob.glob(os.path.join(data, "images", "train", "*.jpg"))))],
                                      chunksize=32) for one in some]
  x, y = np.stack([one[0] for one in all_]).astype(np.float32), np.array([one[1] for one in all_])
  x[..., 1:], x[..., 0] = (x[..., 1:] - 128) * 2, x[..., 0] - 100
  x = (x / 64).reshape(len(x), -1)
  sizes, keys = (x.shape[1], 160, 48, 5), jax.random.split(jax.random.PRNGKey(0), 3)
  p = [(jax.random.normal(keys[i], (sizes[i], sizes[i + 1])) * np.sqrt(2 / sizes[i]) * (.3 if i == 0 else 1), jnp.zeros(sizes[i + 1])) for i in range(3)]

  def net(p, x, key):
    for i, (w, b) in enumerate(p):
      x = x @ w + b
      if i < 2:
        key, now = jax.random.split(key)
        x = jax.nn.relu(x) * jax.random.bernoulli(now, .8, x.shape) / .8
    return x
  weight, steps = jnp.array([1., 3., 1., 2.5, .7]), len(x) // batch
  rule = optax.adamw(optax.cosine_onecycle_schedule(epochs * steps, 2e-3, .1), weight_decay=3e-2)
  state = rule.init(p)

  @jax.jit
  def step(p, state, x, y, key):
    k = jax.random.split(key, 4)
    lighter = jnp.tile(jnp.array([1., 0., 0.]), x.shape[1] // 3) * .3 * jax.random.normal(k[1], (len(x), 1))
    x = x * (1 + .3 * jax.random.uniform(k[0], (len(x), 1), minval=-1, maxval=1)) + lighter + .08 * jax.random.normal(k[3], x.shape)

    def loss(p):
      return (optax.softmax_cross_entropy(net(p, x, k[2]), jax.nn.one_hot(y, 5) * .95 + .01) * weight[y]).mean()
    slope = jax.grad(loss)(p)
    change, state = rule.update(slope, state, p)
    return optax.apply_updates(p, change), state
  order, key = np.random.default_rng(0), jax.random.PRNGKey(1)
  for _ in range(epochs):
    mixed = order.permutation(len(x))
    for i in range(steps):
      key, now = jax.random.split(key)
      p, state = step(p, state, x[mixed[i * batch:(i + 1) * batch]], y[mixed[i * batch:(i + 1) * batch]], now)
  np.savez(os.path.join(work, "lamps.npz"), **{f"{name}{i}": np.asarray(v, np.float16) for i, one in enumerate(p) for name, v in zip("wb", one, strict=True)})


if __name__ == "__main__":
  {"features": features, "lamps": lamps, "head": head}[sys.argv[1]](*sys.argv[2:])
