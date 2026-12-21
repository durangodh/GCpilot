import hashlib
import json

import pytest

from openpilot.selfdrive.modeld import driving_models as dm
from openpilot.selfdrive.modeld import model_prep as mp

DATA = bytes(range(256)) * 40
RT = ('QCOM', 'commit', 'runtime')


class FakeParams(dict):
  def get(self, key, *args, **kwargs):
    return super().get(key)

  def put(self, key, value):
    self[key] = value

  def put_bool(self, key, value):
    self[key] = value


class FakeResponse:
  def __init__(self, body, status=200):
    self.body, self.status_code = body, status

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False

  def raise_for_status(self):
    pass

  def iter_content(self, size):
    for i in range(0, len(self.body), size):
      yield self.body[i:i + size]


@pytest.fixture
def fake_model(tmp_path, monkeypatch):
  monkeypatch.setenv('GC_MODELS_ROOT', str(tmp_path))
  monkeypatch.setattr(dm, 'MODELS', {'fake': {'name': 'fake', 'sha256': hashlib.sha256(DATA).hexdigest(), 'size': len(DATA)}})
  monkeypatch.setattr(mp, 'CHUNK', 1000)
  monkeypatch.setattr(mp, 'FREE_MARGIN', 0)
  return tmp_path / 'fake'


def write_build(folder, artifact=b'built', **changes):
  folder.mkdir(parents=True, exist_ok=True)
  (folder / dm.ARTIFACT_FILE).write_bytes(artifact)
  build = dm.expected_build('fake', *RT) | {'artifact': hashlib.sha256(b'built').hexdigest()} | changes
  (folder / dm.BUILD_FILE).write_text(json.dumps(build))


def test_selected_falls_back_to_the_default(fake_model):
  assert dm.selected(FakeParams()) == dm.DEFAULT
  assert dm.selected(FakeParams(DrivingModel='gone')) == dm.DEFAULT
  assert dm.selected(FakeParams(DrivingModel='fake')) == 'fake'


def test_the_catalog_has_the_k_model():
  assert dm.keys() == [dm.DEFAULT, 'kmodel_nav']
  assert dm.url('kmodel_nav').endswith('/be8b8be38e7369698c3fa38cbffdad702dd88df3df14752066c04d68a364cf81')


def test_u3b_chosen_before_becomes_the_k_model_that_replaced_it(fake_model, tmp_path):
  (tmp_path / 'kmodel_u3b').mkdir()
  (tmp_path / 'kmodel_u3b' / 'driving_supercombo.onnx').write_bytes(b'old')
  fake_model.mkdir()
  params = FakeParams(DrivingModel='kmodel_u3b')
  mp.migrate(params)
  assert params['DrivingModel'] == dm.REPLACED['kmodel_u3b']
  assert not (tmp_path / 'kmodel_u3b').exists()
  assert fake_model.exists()  # a model still offered keeps its files
  (tmp_path / 'other').mkdir()
  mp.migrate(params)
  assert (tmp_path / 'other').exists()  # files that are not ours stay


@pytest.mark.parametrize('old', ['kmodel_f2a', 'kmodel_avg', 'kmodel_dv1'])
def test_an_earlier_k_model_chosen_becomes_the_default(old, tmp_path, monkeypatch):
  monkeypatch.setenv('GC_MODELS_ROOT', str(tmp_path))
  (tmp_path / old).mkdir()
  (tmp_path / old / 'driving_tinygrad.pkl').write_bytes(b'old')
  params = FakeParams(DrivingModel=old)
  mp.migrate(params)
  assert params['DrivingModel'] == dm.DEFAULT
  assert dm.selected(params) == dm.DEFAULT
  assert not (tmp_path / old).exists()  # its ~70 MB model and build are removed


def test_a_build_for_this_runtime_is_used(fake_model):
  write_build(fake_model)
  assert dm.driving_artifact('fake', *RT) == fake_model / dm.ARTIFACT_FILE
  assert mp.is_ready('fake', RT)


@pytest.mark.parametrize('rt', [('QCOM', 'commit', 'other runtime'), ('CPU', 'commit', 'runtime'), ('QCOM', 'old', 'runtime')])
def test_a_build_for_another_runtime_or_device_is_not_used(fake_model, rt):
  write_build(fake_model)
  with pytest.raises(ValueError):
    dm.driving_artifact('fake', *rt)


def test_a_changed_or_missing_build_is_not_used(fake_model):
  with pytest.raises(ValueError):
    dm.driving_artifact('fake', *RT)
  write_build(fake_model, artifact=b'half written')
  with pytest.raises(ValueError):
    dm.driving_artifact('fake', *RT)
  write_build(fake_model, sha256='another model')
  with pytest.raises(ValueError):
    dm.driving_artifact('fake', *RT)


def test_download_checks_the_model_and_shows_progress(fake_model, monkeypatch):
  monkeypatch.setattr(mp.requests, 'get', lambda *args, **kwargs: FakeResponse(DATA))
  params = FakeParams()
  path = mp.download('fake', params, lambda: True)
  assert path.read_bytes() == DATA
  assert params['DrivingModelPrep'] == 'download 99'
  assert not path.with_suffix('.onnx.part').exists()


def test_download_resumes_a_cut_download(fake_model, monkeypatch):
  fake_model.mkdir()
  (fake_model / 'driving_supercombo.onnx.part').write_bytes(DATA[:3000])
  asked = {}

  def get(url, headers, **kwargs):
    asked.update(headers)
    return FakeResponse(DATA[3000:], status=206)
  monkeypatch.setattr(mp.requests, 'get', get)
  assert mp.download('fake', FakeParams(), lambda: True).read_bytes() == DATA
  assert asked == {'Range': 'bytes=3000-'}


def test_download_starts_over_when_the_server_sends_it_all(fake_model, monkeypatch):
  fake_model.mkdir()
  (fake_model / 'driving_supercombo.onnx.part').write_bytes(DATA[:3000])
  monkeypatch.setattr(mp.requests, 'get', lambda *args, **kwargs: FakeResponse(DATA, status=200))
  assert mp.download('fake', FakeParams(), lambda: True).read_bytes() == DATA


def test_a_wrong_download_is_thrown_away(fake_model, monkeypatch):
  monkeypatch.setattr(mp.requests, 'get', lambda *args, **kwargs: FakeResponse(DATA[:-1] + b'x'))
  with pytest.raises(mp.PrepError) as e:
    mp.download('fake', FakeParams(), lambda: True)
  assert (e.value.stage, e.value.reason) == ('download', 'sha256')
  assert not any(fake_model.iterdir())


def test_choosing_another_model_stops_the_download(fake_model, monkeypatch):
  monkeypatch.setattr(mp.requests, 'get', lambda *args, **kwargs: FakeResponse(DATA))
  with pytest.raises(mp.Cancelled):
    mp.download('fake', FakeParams(), lambda: False)


def test_too_little_storage(fake_model, monkeypatch):
  monkeypatch.setattr(mp, 'FREE_MARGIN', 1 << 60)
  with pytest.raises(mp.PrepError) as e:
    mp.download('fake', FakeParams(), lambda: True)
  assert e.value.stage == 'space'


def test_a_failed_build_is_reported_as_build(fake_model, monkeypatch):
  monkeypatch.setattr(mp, 'download', lambda *args: None)

  def build(*args):
    raise RuntimeError('compiler crashed')
  monkeypatch.setattr(mp, 'build', build)
  with pytest.raises(mp.PrepError) as e:
    mp.prepare('fake', FakeParams(DrivingModel='fake'), RT)
  assert e.value.stage == 'build'


@pytest.mark.parametrize('active, chosen, restart', [
  ('default', 'fake', True),   # driving with the default until it got ready
  ('fake', 'fake', False),     # already runs it
  (None, 'fake', False),       # modeld not running
  ('default', 'default', False),  # chosen back before it got ready
])
def test_a_model_that_gets_ready_while_driving_replaces_the_running_one(fake_model, active, chosen, restart):
  params = FakeParams(DrivingModel=chosen, DrivingModelActive=active)
  mp.switch_to('fake', params)
  assert params.get('DrivingModelRestart') is (True if restart else None)


def test_a_finished_download_cut_before_its_check_is_checked_without_asking_again(fake_model, monkeypatch):
  fake_model.mkdir()
  (fake_model / 'driving_supercombo.onnx.part').write_bytes(DATA)

  def get(*args, **kwargs):
    raise AssertionError('the server refuses a range past the end')
  monkeypatch.setattr(mp.requests, 'get', get)
  assert mp.download('fake', FakeParams(), lambda: True).read_bytes() == DATA


def test_a_failed_download_says_why(fake_model, monkeypatch):
  def timeout(*args, **kwargs):
    raise mp.requests.exceptions.ReadTimeout()
  monkeypatch.setattr(mp.requests, 'get', timeout)
  with pytest.raises(mp.PrepError) as e:
    mp.download('fake', FakeParams(), lambda: True)
  assert (e.value.stage, e.value.reason) == ('download', 'ReadTimeout')

  class Forbidden(FakeResponse):
    def raise_for_status(self):
      raise mp.requests.exceptions.HTTPError(response=self)
  monkeypatch.setattr(mp.requests, 'get', lambda *args, **kwargs: Forbidden(b'', status=403))
  with pytest.raises(mp.PrepError) as e:
    mp.download('fake', FakeParams(), lambda: True)
  assert e.value.reason == 'HTTP 403'
