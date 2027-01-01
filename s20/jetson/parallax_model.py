#!/usr/bin/env python3
"""Run on the Jetson: makes the Springbok model and gives it to Jetlink (chosen on the phone: selfdrive/modeld/remote_model.py).

It downloads comma's own ONNX file, adds the outputs with the camera features (parallax_model.patch, 95 KB, made with comma's
exporter: selfdrive/modeld/parallax/vision/export.py of commaai/openpilot b03bf96210), checks the result and runs
`jetlink models import`. Nothing of Jetlink and none of its other models is changed. Needs Python 3 only, 2 GB of free disk.

  python3 parallax_model.py            then choose "Springbok Parallax" on the phone (settings > Jetlink) or on Jetlink's page
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zlib
from pathlib import Path

REPO = 'https://huggingface.co/commaai/openpilot_driving_models/resolve/main'
MODEL = f'{REPO}/96459b27-133d-440c-9c50-3eb0f95bcb58/32768/big_driving_supercombo.onnx'
PATCH = 'https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/parallax_model.patch'
NAME = 'Springbok Parallax'
BLOCK = 4 << 20


def digest(path):
  value = hashlib.sha256()
  with open(path, 'rb') as f:
    while block := f.read(BLOCK):
      value.update(block)
  return value.hexdigest()


def download(url, path, size):
  """Continues where a broken download stopped."""
  done = path.stat().st_size if path.exists() else 0
  if done >= size:
    return
  request = urllib.request.Request(url, headers={'Range': f'bytes={done}-'} if done else {})
  with urllib.request.urlopen(request, timeout=60) as response:
    if done and response.status != 206:
      done = 0
    with open(path, 'ab' if done else 'wb') as f:
      while block := response.read(BLOCK):
        f.write(block)
        done += len(block)
        print(f'\r모델 받는 중 {100 * done // size}%', end='', flush=True)
  print()


def read_patch(data):
  head, new = zlib.decompress(data).split(b'\n', 1)
  return json.loads(head), new


def apply(patch, new, source, result):
  at = 0
  with open(source, 'rb') as old, open(result, 'wb') as out:
    for op in patch['ops']:
      if op[0] == 'n':
        out.write(new[at:at + op[1]])
        at += op[1]
        continue
      old.seek(op[1])
      left = op[2]
      while left:
        block = old.read(min(BLOCK, left))
        if not block:
          raise EOFError('the model file is too short')
        out.write(block)
        left -= len(block)


def main():
  folder = Path(sys.argv[1] if len(sys.argv) > 1 else '~/parallax_model').expanduser()
  folder.mkdir(parents=True, exist_ok=True)
  near = Path(__file__).with_name('parallax_model.patch')
  patch, new = read_patch(near.read_bytes() if near.exists() else urllib.request.urlopen(PATCH, timeout=60).read())
  source, result = folder / 'springbok.onnx', folder / 'springbok_parallax.onnx'
  if not (result.exists() and digest(result) == patch['result']):
    if shutil.disk_usage(folder).free < 2.2 * patch['result_size'] and not source.exists():
      sys.exit('저장 공간이 모자라요. 2GB쯤 비워 주세요.')
    download(MODEL, source, patch['source_size'])
    if digest(source) != patch['source']:
      source.unlink()
      sys.exit('받은 모델이 맞지 않아요. 다시 실행해 주세요.')
    print('모델을 바꾸는 중')
    apply(patch, new, source, result)
    if digest(result) != patch['result']:
      result.unlink()
      sys.exit('만든 모델이 맞지 않아요.')
  if source.exists():
    source.unlink()
  jetlink = shutil.which('jetlink') or os.path.expanduser('~/.local/bin/jetlink')
  if not os.path.exists(jetlink):
    sys.exit(f'모델은 만들었어요: {result}\njetlink 명령을 못 찾았어요.')
  subprocess.run([jetlink, 'models', 'import', str(result), '--name', NAME], check=True)
  result.unlink()  # Jetlink has its own copy
  print(f'끝났어요. S20의 설정 > Jetlink > 빅모델 선택에서 "{NAME}"를 고르세요. 처음엔 몇 분 준비해요.')


if __name__ == '__main__':
  main()
