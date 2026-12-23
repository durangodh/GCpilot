#!/usr/bin/env python3
"""Gets the driving model chosen in Settings > Software ready while openpilot is not engaged (the phone may have no
battery, so it does not wait for offroad): downloads it (resuming a cut download), checks its sha256 and builds it for
this phone with the default model's runtime (driving_models.py), the build at the lowest CPU priority. Engaging stops it
(manager); it goes on once disengaged. A model that gets ready while driving replaces the running one (manager restarts
modeld, not engaged).

Params:
  DrivingModel       the chosen model (driving_models.MODELS key, or 'default')
  DrivingModelPrep   what it is doing: 'download <percent>', 'build', 'failed download|build|space', '' when idle
  DrivingModelReady  the models built for this runtime, comma separated (checked again at each start)
  DrivingModelRestart  set when the chosen model got ready while modeld runs another one
A failed model is tried again after RETRY_S (a cut download after DOWNLOAD_RETRY_S, from where it stopped), or when it
is chosen again; DrivingModelPrep then says why ('failed download ReadTimeout', 'failed download HTTP 403'). Choosing another model stops the work.

On the phone's GPU a model that is ready is then tuned (tune()): it is also built with the kernel layouts and the waiting
rule of comma's "modeld: add lossless QCOM Adreno 630 compiler opts" (9f2dd0c; the runtime's codegen/opt/qcom_layout.py and
runtime/ops_qcom.py), each build is timed against the first one on this GPU (gpu_compare.py), and the fastest one that gives
the same results stays. tune.json keeps what was measured, so an interrupted tuning goes on where it was.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import requests

import cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld import driving_models as dm

RETRY_S = 300.
DOWNLOAD_RETRY_S = 30.
CHUNK = 1 << 20
FREE_MARGIN = 100 << 20  # besides the model and its build (about its own size again)
TUNE_FILE = 'tune.json'
# the builds to try: the runtime's settings for each
TUNE_BUILDS = {
  'waits': {'QCOM_LAYOUT': '0', 'QCOM_DEP': '1'},
  'layout4': {'QCOM_LAYOUT': '2', 'QCOM_DEP': '1'},
  'layout8': {'QCOM_LAYOUT': '1', 'QCOM_DEP': '1'},
}
STILL_POLL_S = 1.
TUNE_MIN_GAIN = 0.03  # below this the first build stays
TUNE_MAX_ERROR = 0.01  # float16 rounding, as the sums are added in another order


class Cancelled(Exception):
  pass


class PrepError(Exception):
  def __init__(self, stage, reason=''):
    super().__init__(f'{stage} {reason}'.strip())
    self.stage, self.reason = stage, reason


def reason_of(e):
  """a short reason for the screen: the HTTP status, else the error's name"""
  response = getattr(e, 'response', None)
  if response is not None and getattr(response, 'status_code', None):
    return f'HTTP {response.status_code}'
  return type(e).__name__


def runtime():
  """(device, tinygrad commit, runtime sha256) of the default model's runtime"""
  from openpilot.selfdrive.modeld.runners import tinygrad_setup
  from openpilot.selfdrive.modeld.runners.artifacts import load_manifest, runtime_hash
  return os.environ['DEV'].split(':')[0], load_manifest()['tinygrad_commit'], runtime_hash(), tinygrad_setup.RUNTIME_ROOT


def is_ready(key, rt):
  try:
    dm.driving_artifact(key, *rt[:3])
    return True
  except ValueError:
    return False


def download(key, params, keep_going):
  info = dm.MODELS[key]
  folder = dm.model_dir(key)
  folder.mkdir(parents=True, exist_ok=True)
  path = folder / dm.MODEL_FILE
  if path.is_file() and path.stat().st_size == info['size'] and dm.sha256(path) == info['sha256']:
    return path
  part = path.with_suffix('.onnx.part')
  have = part.stat().st_size if part.is_file() else 0
  if have > info['size']:
    part.unlink()
    have = 0
  if shutil.disk_usage(folder).free < 2 * info['size'] - have + FREE_MARGIN:
    raise PrepError('space')
  if have == info['size']:
    return check(part, path, info)  # downloaded, cut before it was checked (asking for the rest would be refused)
  try:
    headers = {'Range': f'bytes={have}-'} if have else {}
    with requests.get(dm.url(key), headers=headers, stream=True, timeout=30) as r:
      r.raise_for_status()
      if r.status_code != 206:
        have = 0
      with part.open('ab' if have else 'wb') as file:
        last = None
        for chunk in r.iter_content(CHUNK):
          if not keep_going():
            raise Cancelled
          file.write(chunk)
          have += len(chunk)
          percent = min(99, have * 100 // info['size'])
          if percent != last:
            params.put('DrivingModelPrep', f'download {percent}')
            last = percent
  except requests.RequestException as e:
    raise PrepError('download', reason_of(e)) from e
  return check(part, path, info)


def check(part, path, info):
  size = part.stat().st_size
  if size != info['size'] or dm.sha256(part) != info['sha256']:
    part.unlink()
    raise PrepError('download', 'size' if size != info['size'] else 'sha256')
  part.replace(path)
  return path


def run_child(args, env, keep_going, stage, **kwargs):
  """a child process at the lowest CPU priority, stopped when the work is; its output when asked for (stdout=PIPE)"""
  proc = subprocess.Popen([sys.executable, *args], env=env, preexec_fn=lambda: os.nice(19), text=True, **kwargs)
  try:
    while proc.poll() is None:
      if not keep_going():
        raise Cancelled
      time.sleep(1.)
    if proc.returncode != 0:
      raise PrepError(stage)
    return proc.stdout.read() if proc.stdout is not None else ''
  finally:
    if proc.poll() is None:
      proc.kill()
      proc.wait()


def compile_model(key, target, keep_going, rt, settings=None):
  """the model compiled to target, the way compile_driving.py compiles the default"""
  runtime_root = rt[3]
  env = dict(os.environ, PYTHONPATH=str(runtime_root)) | (settings or {})
  compiler = runtime_root / 'examples' / 'openpilot' / 'compile_onnx.py'
  run_child([str(compiler), str(dm.model_dir(key) / dm.MODEL_FILE), str(target), '--out-of-band', '--benchmark-runs', '1'],
            env, keep_going, 'build')


def install(key, compiled, rt, **extra):
  """compiled becomes the model's build"""
  folder = dm.model_dir(key)
  build_path = folder / dm.BUILD_FILE
  build_temporary = build_path.with_suffix('.json.tmp')
  info = dm.expected_build(key, *rt[:3]) | {'artifact': dm.sha256(compiled)} | extra
  build_path.unlink(missing_ok=True)
  compiled.replace(folder / dm.ARTIFACT_FILE)
  build_temporary.write_text(json.dumps(info, indent=2) + '\n')
  build_temporary.replace(build_path)


def build(key, params, keep_going, rt):
  """driving_tinygrad.pkl and build.json for a downloaded model, the way compile_driving.py builds the default"""
  folder = dm.model_dir(key)
  temporary = (folder / dm.ARTIFACT_FILE).with_suffix('.pkl.tmp')
  params.put('DrivingModelPrep', 'build')
  (folder / dm.BUILD_FILE).unlink(missing_ok=True)
  try:
    compile_model(key, temporary, keep_going, rt)
    install(key, temporary, rt)
  finally:
    temporary.unlink(missing_ok=True)


def load_tune(key, rt):
  """what was measured for this model and runtime: {'base': sha256 of the first build, 'results': {build: ...}, 'done': bool}"""
  fresh = {'build': dm.expected_build(key, *rt[:3]), 'base': None, 'results': {}, 'done': False}
  try:
    tuned = json.loads((dm.model_dir(key) / TUNE_FILE).read_text())
    return tuned if tuned['build'] == fresh['build'] and {'base', 'results', 'done'} <= tuned.keys() else fresh
  except (OSError, ValueError, KeyError, TypeError, AttributeError):
    return fresh


def save_tune(key, tuned):
  path = dm.model_dir(key) / TUNE_FILE
  temporary = path.with_suffix('.json.tmp')
  temporary.write_text(json.dumps(tuned, indent=2) + '\n')
  temporary.replace(path)


def usable(result):
  return result.get('steady') is True and result['error'] <= TUNE_MAX_ERROR and \
    result['other_ms'] <= result['base_ms'] * (1. - TUNE_MIN_GAIN)


def standing():
  """() -> True unless the car moves: the timing takes the GPU from the model that runs meanwhile"""
  sm = messaging.SubMaster(['carState'])

  def still():
    sm.update(0)
    return not sm.alive['carState'] or abs(sm['carState'].vEgo) < 0.1
  return still


def tune(key, keep_going, rt, still=lambda: True):
  """tries TUNE_BUILDS against the first build and installs the fastest; True when the build changed"""
  folder = dm.model_dir(key)
  tuned = load_tune(key, rt)
  base = folder / dm.ARTIFACT_FILE
  build_info = json.loads((folder / dm.BUILD_FILE).read_text())
  compiled = {name: folder / f'tune_{name}.pkl' for name in TUNE_BUILDS}
  if 'tuned' in build_info or (tuned['done'] and tuned['base'] == build_info['artifact']):
    for path in compiled.values():
      path.unlink(missing_ok=True)
    return False
  if tuned['base'] != build_info['artifact']:  # another first build
    tuned |= {'base': build_info['artifact'], 'results': {}, 'done': False}
  for name, settings in TUNE_BUILDS.items():
    if name in tuned['results']:
      continue
    if shutil.disk_usage(folder).free < 2 * dm.MODELS[key]['size'] + FREE_MARGIN:
      return False  # tried again at the next start
    try:
      # built before an interruption while it waited for its timing: not built again
      if not (compiled[name].is_file() and tuned.get('built') == dm.sha256(compiled[name])):
        temporary = compiled[name].with_suffix('.pkl.tmp')
        try:
          compile_model(key, temporary, keep_going, rt, settings)
          temporary.replace(compiled[name])
        finally:
          temporary.unlink(missing_ok=True)
        tuned['built'] = dm.sha256(compiled[name])
        save_tune(key, tuned)
      waited = 0
      while waited < 2:  # standing for a moment, which also lets a first carState arrive
        if not keep_going():
          raise Cancelled
        waited = waited + 1 if still() else 0
        time.sleep(STILL_POLL_S)
      out = run_child(['-m', 'openpilot.selfdrive.modeld.gpu_compare', str(base), str(compiled[name])], dict(os.environ),
                      keep_going, 'compare', stdout=subprocess.PIPE)
      tuned['results'][name] = json.loads(out.strip().splitlines()[-1])
    except (PrepError, OSError, ValueError, IndexError) as e:
      tuned['results'][name] = {'failed': reason_of(e) if not isinstance(e, PrepError) else e.stage}
    # only the best so far is kept
    good = {n: r['other_ms'] / r['base_ms'] for n, r in tuned['results'].items() if compiled[n].is_file() and usable(r)}
    best = min(good, key=good.get) if good else None
    for n, path in compiled.items():
      if n != best:
        path.unlink(missing_ok=True)
    save_tune(key, tuned)
    cloudlog.warning(f'driving model {key}: tuning {name}: {tuned["results"][name]}')
  good = {n: r['other_ms'] / r['base_ms'] for n, r in tuned['results'].items() if compiled[n].is_file() and usable(r)}
  best = min(good, key=good.get) if good else None
  if best is not None:  # a copy: cut while installing, the model is built again and the measured best is still there
    temporary = compiled[best].with_suffix('.pkl.tmp')
    try:
      shutil.copyfile(compiled[best], temporary)
      install(key, temporary, rt, tuned=best)
    finally:
      temporary.unlink(missing_ok=True)
    compiled[best].unlink()
  else:
    save_tune(key, tuned | {'done': True})
  return best is not None


def prepare(key, params, rt):
  def keep_going():
    return dm.selected(params) == key
  steps = (('download', lambda: download(key, params, keep_going)), ('build', lambda: build(key, params, keep_going, rt)))
  for stage, step in steps:
    try:
      step()
    except (PrepError, Cancelled):
      raise
    except Exception as e:
      raise PrepError(stage, reason_of(e)) from e
  if not is_ready(key, rt):
    raise PrepError('build')


def switch_to(key, params):
  """modeld runs another model than the one that just got ready (and still chosen): have manager restart it"""
  active = params.get('DrivingModelActive')
  if active and active != key and dm.selected(params) == key:
    params.put_bool('DrivingModelRestart', True)


def migrate(params):
  """a replaced model chosen before becomes its replacement; the replaced models' own folders are removed (only theirs:
  the folder may hold other files)"""
  chosen = params.get('DrivingModel')
  if chosen in dm.REPLACED:
    params.put('DrivingModel', dm.REPLACED[chosen])
  for key in dm.REPLACED:
    shutil.rmtree(dm.model_dir(key), ignore_errors=True)


def keep_tuned(key, params, rt):
  """tunes a ready model; a faster build replaces the one that drives (manager restarts modeld, not engaged)"""
  try:
    if tune(key, lambda: dm.selected(params) == key, rt, standing()) and params.get('DrivingModelActive') == key:
      params.put_bool('DrivingModelRestart', True)
  except Cancelled:
    return
  except Exception:
    cloudlog.exception(f'driving model {key}: tuning failed')


def main():
  params = Params()
  migrate(params)
  rt = runtime()
  ready = {key for key in dm.MODELS if is_ready(key, rt)}
  params.put('DrivingModelReady', ','.join(sorted(ready)))
  params.put('DrivingModelPrep', '')
  failed_at = {}
  last_key = None
  from openpilot.selfdrive.modeld.runners.tinygrad_setup import uses_ir3
  to_tune = set(dm.MODELS) if uses_ir3() else set()
  while True:
    key = dm.selected(params)
    if key != last_key:
      failed_at.clear()
      last_key = key
    if key != dm.DEFAULT and key not in ready and time.monotonic() - failed_at.get(key, -RETRY_S) >= RETRY_S:
      try:
        prepare(key, params, rt)
        ready.add(key)
        params.put('DrivingModelReady', ','.join(sorted(ready)))
        params.put('DrivingModelPrep', '')
        cloudlog.warning(f'driving model {key} ready')
        switch_to(key, params)
      except Cancelled:
        params.put('DrivingModelPrep', '')
      except PrepError as e:
        cloudlog.exception(f'driving model {key}: {e.stage} failed')
        # a cut download goes on from where it stopped, soon
        failed_at[key] = time.monotonic() - (RETRY_S - DOWNLOAD_RETRY_S if e.stage == 'download' else 0.)
        params.put('DrivingModelPrep', f'failed {e.stage} {e.reason}'.strip())
    elif key in ready and key in to_tune:
      to_tune.discard(key)  # once per start: a failure does not repeat all the time
      keep_tuned(key, params, rt)
    time.sleep(1.)


if __name__ == '__main__':
  main()
