"""After dropped camera frames the model is not run and nothing is returned (the reference's prepare_only)."""
import numpy as np

from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.runners.driving_model import DrivingModel


class Copy:
  def __init__(self):
    self.copies = 0

  def copy_from(self, _):
    self.copies += 1


def fake_model():
  model = object.__new__(DrivingModel)
  model.frame_copy_size = 16
  model.frames = np.zeros((2, 16), np.uint8)
  model.frame_copies = ['f0', 'f1']
  model.map_frames = False
  model.npy = {'tfm': np.zeros((2, 3, 3), np.float32), 'desire': np.zeros(ModelConstants.DESIRE_LEN, np.float32),
               'traffic_convention': np.zeros(2, np.float32), 'action_t': np.zeros(2, np.float32)}
  model.prev_desire = np.zeros(ModelConstants.DESIRE_LEN, np.float32)
  model.k_navigation = model.nav_map = False
  model.input_device = Copy()
  model.input_host = None
  model.calls = []
  model.run_warp = lambda **kw: model.calls.append('warp') or 'img'
  model.run_model = lambda **kw: model.calls.append('model')
  model.image_filter = None
  model.input_queues = {}
  model.transforms = None
  return model


def run(model, prepare_only):
  frames = [np.zeros(16, np.uint8), np.zeros(16, np.uint8)]
  return model.run(frames, np.zeros((2, 3, 3), np.float32), np.zeros(ModelConstants.DESIRE_LEN, np.float32),
                   np.zeros(2, np.float32), np.zeros(2, np.float32), prepare_only=prepare_only)


def test_a_frame_after_dropped_frames_runs_only_the_warp():
  model = fake_model()
  assert run(model, True) is None
  assert model.calls == ['warp']
  assert 'new_img' not in model.input_queues
