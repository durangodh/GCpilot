"""Download comma's big model (selfdrive/modeld/big_model.json) from its official repository and check it."""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

URL = 'https://huggingface.co/commaai/openpilot_driving_models/resolve/main/{}/big_driving_supercombo.onnx'


def digest(path):
  value = hashlib.sha256()
  with path.open('rb') as f:
    while block := f.read(4 << 20):
      value.update(block)
  return value.hexdigest()


def main(spec_path, output):
  spec = json.loads(Path(spec_path).read_text())
  output = Path(output)
  if output.is_file() and digest(output) == spec['sha256']:
    print('model already here')
    return 0
  part = output.with_suffix('.part')
  # the checkpoint is <run>/<step>/<model>/<step>: the repository's folder is the last two
  url = URL.format('/'.join(spec['checkpoint'].split('/')[-2:]))
  done = part.stat().st_size if part.is_file() else 0
  if done < spec['nbytes']:
    request = urllib.request.Request(url, headers={'Range': f'bytes={done}-'} if done else {})
    with urllib.request.urlopen(request, timeout=60) as response:
      if done and response.status != 206:
        done = 0
      with part.open('ab' if done else 'wb') as f:
        while block := response.read(4 << 20):
          f.write(block)
          done += len(block)
          print(f'\rdownloading the model: {100 * done // spec["nbytes"]}%', end='', flush=True)
    print()
  if part.stat().st_size != spec['nbytes'] or digest(part) != spec['sha256']:
    if part.stat().st_size >= spec['nbytes']:
      part.unlink()
    print('the download is incomplete or wrong; run it again')
    return 1
  part.replace(output)
  return 0


if __name__ == '__main__':
  sys.exit(main(*sys.argv[1:]))
