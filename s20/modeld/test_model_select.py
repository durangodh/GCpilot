"""Driving model: CD210 when built, the default model otherwise."""
import json

import pytest

from openpilot.selfdrive.modeld import compile_driving, modeld
from openpilot.selfdrive.modeld.runners import artifacts
from openpilot.selfdrive.modeld.runners.artifacts import CD210_ONNX, CD210_ARTIFACT


class FakeModel:
  def __init__(self):
    self.warm = False

  def warmup(self):
    self.warm = True


class Default(FakeModel):
  pass


class Cd210(FakeModel):
  pass


class BrokenCd210(FakeModel):
  def __init__(self):
    raise ValueError('CD210 is not part of this build')


@pytest.fixture
def models(monkeypatch):
  monkeypatch.setattr(modeld, 'DrivingModel', Default)
  monkeypatch.setattr(modeld, 'Cd210Model', Cd210)


def test_cd210_runs(models):
  model = modeld.load_model()
  assert type(model) is Cd210 and model.warm


def test_cd210_unavailable_runs_default(models, monkeypatch):
  monkeypatch.setattr(modeld, 'Cd210Model', BrokenCd210)
  model = modeld.load_model()
  assert type(model) is Default and model.warm


def test_cd210_failing_warmup_runs_default(models, monkeypatch):
  class FailingWarmup(Cd210):
    def warmup(self):
      raise RuntimeError('Driving model returned non-finite output')
  monkeypatch.setattr(modeld, 'Cd210Model', FailingWarmup)
  assert type(modeld.load_model()) is Default


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
  monkeypatch.setattr(artifacts, 'MODELS_DIR', tmp_path)
  monkeypatch.setattr(compile_driving, 'MODELS_DIR', tmp_path)
  (tmp_path / CD210_ONNX).write_bytes(b'onnx')
  (tmp_path / CD210_ARTIFACT).write_bytes(b'pkl')
  return tmp_path


def manifest_for(path):
  return {'optional_models': {CD210_ONNX: {'sha256': artifacts.sha256(path / CD210_ONNX)}}}


def write_build(path, manifest, artifact_sha):
  build = {'optional_models': manifest['optional_models'], 'optional_artifacts': {CD210_ARTIFACT: artifact_sha}}
  (path / 'driving_build.json').write_text(json.dumps(build))


def test_validate_cd210(models_dir):
  manifest = manifest_for(models_dir)
  write_build(models_dir, manifest, artifacts.sha256(models_dir / CD210_ARTIFACT))
  artifacts.validate_cd210(manifest)


def test_validate_cd210_stale_artifact(models_dir):
  manifest = manifest_for(models_dir)
  write_build(models_dir, manifest, 'stale')
  with pytest.raises(ValueError):
    artifacts.validate_cd210(manifest)


def test_validate_cd210_not_built(models_dir):
  manifest = manifest_for(models_dir)
  (models_dir / 'driving_build.json').write_text('{}')
  with pytest.raises(ValueError):
    artifacts.validate_cd210(manifest)


def test_compile_skips_changed_onnx(models_dir, monkeypatch):
  def no_compile(*args, **kwargs):
    raise AssertionError('compiled')
  monkeypatch.setattr(compile_driving.subprocess, 'run', no_compile)
  manifest = {'optional_models': {CD210_ONNX: {'sha256': 'other'}}}
  assert compile_driving.compile_optional(manifest, {}) == {}
  assert not (models_dir / CD210_ARTIFACT).exists()


def test_compile_failure_leaves_default_only(models_dir, monkeypatch):
  def fail(*args, **kwargs):
    raise compile_driving.subprocess.CalledProcessError(1, args[0])
  monkeypatch.setattr(compile_driving.subprocess, 'run', fail)
  assert compile_driving.compile_optional(manifest_for(models_dir), {}) == {}
  assert not (models_dir / CD210_ARTIFACT).exists()


def test_compile_records_artifact(models_dir, monkeypatch):
  def build(cmd, **kwargs):
    (models_dir / CD210_ARTIFACT).with_suffix('.pkl.tmp').write_bytes(b'built')
  monkeypatch.setattr(compile_driving.subprocess, 'run', build)
  manifest = manifest_for(models_dir)
  result = compile_driving.compile_optional(manifest, {})
  assert result['optional_models'] == manifest['optional_models']
  assert result['optional_artifacts'] == {CD210_ARTIFACT: artifacts.sha256(models_dir / CD210_ARTIFACT)}
