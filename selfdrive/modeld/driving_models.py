"""The driving models to choose from (Settings > Software > Driving Model).

'default' is the model in the repository (models/driving_supercombo.onnx), built by scons. Each other model is downloaded
by model_prep.py (while not engaged), checked against its sha256 and built for this phone into its own folder:

  <root>/<key>/driving_supercombo.onnx   the model, as downloaded
  <root>/<key>/driving_tinygrad.pkl      built with the same runtime as the default (the warp is the default's)
  <root>/<key>/build.json                what it was built from: the model's sha256, runtime, device, the artifact's sha256

modeld loads the selected model when its build matches (driving_artifact()), else the default.
"""
import hashlib
import json
import os
from pathlib import Path

DEFAULT = 'default'
MODEL_FILE = 'driving_supercombo.onnx'
ARTIFACT_FILE = 'driving_tinygrad.pkl'
BUILD_FILE = 'build.json'
LFS_URL = 'https://huggingface.co/buckets/commaai/openpilot-lfs/resolve/sha256/{}'

MODELS = {
  # K-model Nav: comma's k-model branch, "experiment: k-model stage9_step5_steer_only_ribbon" (456c968, 2026-12-23), with
  # the route's next maneuver (navigation, selfdrive/navigation/odin.py) and the route map (nav_map,
  # selfdrive/navigation/mapsd.py) as inputs. The route acts on its steering output much more than in the model it
  # replaced, intact_10c_s5q_winner (be8b8be3...), under the same key: a phone with the old file downloads and builds
  # this one. nav_heading_half_window: the model's own (its metadata), m, for the map's heading
  'kmodel_nav': {
    'name': 'K-model Nav',
    'sha256': 'e753a074afe37bb97a06795ce8842b50ae17765e4035874566305b9a6f12cc07',
    'size': 68650041,
    'nav_heading_half_window': 20.0,
  },
}
# models that were offered before: chosen, they become the model that replaced them (the default when none did);
# their folders are removed
REPLACED = {'kmodel_u3b': DEFAULT, 'kmodel_f2a': DEFAULT, 'kmodel_avg': DEFAULT, 'kmodel_dv1': DEFAULT}


def keys():
  return [DEFAULT, *MODELS]


def selected(params):
  key = params.get('DrivingModel') or DEFAULT
  return key if key in MODELS else DEFAULT


def root() -> Path:
  if 'GC_MODELS_ROOT' in os.environ:
    return Path(os.environ['GC_MODELS_ROOT'])
  if Path('/data').is_dir() and os.access('/data', os.W_OK):
    return Path('/data/models')
  return Path.home() / '.comma' / 'models'


def model_dir(key) -> Path:
  return root() / key


def url(key):
  return LFS_URL.format(MODELS[key]['sha256'])


def sha256(path):
  with Path(path).open('rb') as file:
    return hashlib.file_digest(file, 'sha256').hexdigest()


def expected_build(key, device, tinygrad_commit, runtime_sha256):
  return dict(model=key, sha256=MODELS[key]['sha256'], device=device, tinygrad_commit=tinygrad_commit,
              runtime_sha256=runtime_sha256)


def driving_artifact(key, device, tinygrad_commit, runtime_sha256) -> Path:
  """the built model of a downloaded model, when it was built from that model with this runtime for this device;
  ValueError otherwise"""
  if key not in MODELS:
    raise ValueError(f'Unknown driving model: {key}')
  folder = model_dir(key)
  try:
    build = json.loads((folder / BUILD_FILE).read_text())
  except (OSError, ValueError) as e:
    raise ValueError(f'Driving model {key} is not built') from e
  if any(build.get(k) != v for k, v in expected_build(key, device, tinygrad_commit, runtime_sha256).items()):
    raise ValueError(f'Driving model {key} was built for another model, runtime or device')
  artifact = folder / ARTIFACT_FILE
  if not artifact.is_file() or build.get('artifact') != sha256(artifact):
    raise ValueError(f'Driving model {key} artifact is incomplete or stale')
  return artifact
