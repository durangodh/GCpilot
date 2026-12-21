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
"""
import json
import os
import shutil
import subprocess
import sys
import time

import requests

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld import driving_models as dm

RETRY_S = 300.
DOWNLOAD_RETRY_S = 30.
CHUNK = 1 << 20
FREE_MARGIN = 100 << 20  # besides the model and its build (about its own size again)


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


def build(key, params, keep_going, rt):
  """driving_tinygrad.pkl and build.json for a downloaded model, the way compile_driving.py builds the default"""
  device, commit, runtime_sha, runtime_root = rt
  folder = dm.model_dir(key)
  target = folder / dm.ARTIFACT_FILE
  temporary = target.with_suffix('.pkl.tmp')
  build_path = folder / dm.BUILD_FILE
  build_temporary = build_path.with_suffix('.json.tmp')
  params.put('DrivingModelPrep', 'build')
  build_path.unlink(missing_ok=True)
  env = dict(os.environ, PYTHONPATH=str(runtime_root))
  compiler = runtime_root / 'examples' / 'openpilot' / 'compile_onnx.py'
  proc = subprocess.Popen([sys.executable, str(compiler), str(folder / dm.MODEL_FILE), str(temporary),
                           '--out-of-band', '--benchmark-runs', '1'], env=env, preexec_fn=lambda: os.nice(19))
  try:
    while proc.poll() is None:
      if not keep_going():
        raise Cancelled
      time.sleep(1.)
    if proc.returncode != 0:
      raise PrepError('build')
    info = dm.expected_build(key, device, commit, runtime_sha)
    info['artifact'] = dm.sha256(temporary)
    temporary.replace(target)
    build_temporary.write_text(json.dumps(info, indent=2) + '\n')
    build_temporary.replace(build_path)
  finally:
    if proc.poll() is None:
      proc.kill()
      proc.wait()
    for path in (temporary, build_temporary):
      path.unlink(missing_ok=True)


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


def main():
  params = Params()
  migrate(params)
  rt = runtime()
  ready = {key for key in dm.MODELS if is_ready(key, rt)}
  params.put('DrivingModelReady', ','.join(sorted(ready)))
  params.put('DrivingModelPrep', '')
  failed_at = {}
  last_key = None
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
    time.sleep(1.)


if __name__ == '__main__':
  main()
