"""Make comma's big model (selfdrive/modeld/big_model.json) for the Jetson from comma's own published file, and check it.

comma publishes the model compiled for its external GPU. The weights are in that file unchanged; big_model_graph.onnx.gz
is the model's graph, whose weights point to their places in it.
"""
import gzip
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import onnx

# commaai/openpilot 9fc00bc: openpilot/selfdrive/modeld/models/big_driving_tinygrad.pkl, from comma's public file store
WEIGHTS_SHA256 = '8e0282c3a3d8dc6a1e355f947cec0df80ef6a5d21f0ce373edb8e23ec6543476'
WEIGHTS_SIZE = 762157659
URL = f'https://huggingface.co/buckets/commaai/openpilot-lfs/resolve/sha256/{WEIGHTS_SHA256}'
GRAPH = Path(__file__).with_name('big_model_graph.onnx.gz')


def digest(path):
  value = hashlib.sha256()
  with path.open('rb') as f:
    while block := f.read(4 << 20):
      value.update(block)
  return value.hexdigest()


def download(path):
  """Continues where a broken download stopped."""
  done = path.stat().st_size if path.is_file() else 0
  if done < WEIGHTS_SIZE:
    request = urllib.request.Request(URL, headers={'Range': f'bytes={done}-'} if done else {})
    with urllib.request.urlopen(request, timeout=60) as response:
      if done and response.status != 206:
        done = 0
      with path.open('ab' if done else 'wb') as f:
        while block := response.read(4 << 20):
          f.write(block)
          done += len(block)
          print(f'\rdownloading the model: {100 * done // WEIGHTS_SIZE}%', end='', flush=True)
    print()
  if path.stat().st_size == WEIGHTS_SIZE and digest(path) == WEIGHTS_SHA256:
    return True
  if path.stat().st_size >= WEIGHTS_SIZE:
    path.unlink()
  return False


def main(spec_path, output):
  spec = json.loads(Path(spec_path).read_text())
  output = Path(output)
  if output.is_file() and digest(output) == spec['sha256']:
    print('model already here')
    return 0
  weights = output.with_name('weights')  # the name the graph points to
  if not download(weights):
    print('the download is incomplete or wrong; run it again')
    return 1
  model = onnx.load_model_from_string(gzip.decompress(GRAPH.read_bytes()))
  onnx.load_external_data_for_model(model, str(output.parent))
  part = output.with_suffix('.part')
  part.write_bytes(model.SerializeToString(deterministic=True))
  if digest(part) != spec['sha256']:
    part.unlink()
    print('the model made here is not the expected one')
    return 1
  part.replace(output)
  weights.unlink()
  return 0


if __name__ == '__main__':
  sys.exit(main(*sys.argv[1:]))
