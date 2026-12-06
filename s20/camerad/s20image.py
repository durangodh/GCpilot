"""The S20 picture brought closer to a comma 3's before the model sees it (s20camerad, HAL bridge mode).

The S20 ISP makes pictures for people: bright shadows and strong colour. The comma 3's are darker in the mid tones
and pale (the model learned those). Two lookup tables per camera do it in the copy s20camerad makes anyway: luma
through a power curve (out = in^gamma, >1 darker mid tones, black and white stay), and chroma pulled toward grey by
a factor, both between their day and night values by the bridge's night (hal/CommaAe.java or NightAe.java, 0 day .. 1 night).
Each table works on two bytes at once (65536 uint16 entries), and the chroma table also turns the HAL's NV21 into
NV12: no extra pass. Sharpening and noise are the ISP's (edge enhancement off, noise reduction off).

Settings in /s20share/camera.conf (key=value; the camera bridge reads the same file):
  image=0                      off (a plain copy)
  ygamma_day=1.2 ygamma_night=1.1 chroma_day=0.8 chroma_night=0.7
"""
import os
import numpy as np

DEFAULTS = {"image": 1.0, "ygamma_day": 1.2, "ygamma_night": 1.1, "chroma_day": 0.8, "chroma_night": 0.7}
STEPS = 10  # night in tenths: a table per step, made when first needed


def read_conf(path: str) -> dict:
  conf = dict(DEFAULTS)
  try:
    with open(path) as f:
      for line in f:
        line = line.split("#", 1)[0].strip()
        k, eq, v = line.partition("=")
        if eq and k.strip() in DEFAULTS:
          try:
            conf[k.strip()] = float(v)
          except ValueError:
            pass
  except OSError:
    pass
  return conf


def pair_table(lo: np.ndarray, hi: np.ndarray, swap: bool = False) -> np.ndarray:
  """uint16 table: a word's low byte through lo, high byte through hi (swap: the results change places)"""
  w = np.arange(65536, dtype=np.uint32)
  a, b = lo[w & 0xff].astype(np.uint32), hi[w >> 8].astype(np.uint32)
  return ((a << 8) | b).astype(np.uint16) if swap else ((b << 8) | a).astype(np.uint16)


def luma_curve(gamma: float) -> np.ndarray:
  x = np.arange(256) / 255.0
  return np.clip(np.round(255.0 * x ** gamma), 0, 255).astype(np.uint8)


def chroma_curve(k: float) -> np.ndarray:
  return np.clip(np.round((np.arange(256) - 128.0) * k + 128.0), 0, 255).astype(np.uint8)


class ImageMatch:
  def __init__(self, conf: dict, nv21: bool):
    self.conf, self.nv21 = conf, nv21
    self.on = conf["image"] != 0
    self.cache: dict[int, tuple] = {}

  def tables(self, night: float):
    """(luma table or None, chroma table or None) for this night (0..1); None: plain copy"""
    step = int(round(min(max(night, 0.0), 1.0) * STEPS))
    t = self.cache.get(step)
    if t is None:
      n = step / STEPS
      c = self.conf
      gamma = c["ygamma_day"] + (c["ygamma_night"] - c["ygamma_day"]) * n
      k = c["chroma_day"] + (c["chroma_night"] - c["chroma_day"]) * n
      ly = None
      if self.on and abs(gamma - 1.0) > 1e-3:
        cy = luma_curve(gamma)
        ly = pair_table(cy, cy)
      luv = None
      if self.on and abs(k - 1.0) > 1e-3:
        cc = chroma_curve(k)
        luv = pair_table(cc, cc, swap=self.nv21)  # NV21 (V,U) -> NV12 (U,V) in the same lookup
      t = self.cache[step] = (ly, luv)
    return t


def default_conf_path() -> str:
  return os.path.join(os.getenv("S20_SHARE", "/s20share"), "camera.conf")
