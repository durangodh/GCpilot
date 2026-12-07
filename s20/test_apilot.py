import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFS = os.path.join(ROOT, "selfdrive", "apilot.json")
KEYS = os.path.join(ROOT, "common", "params_keys.h")


def test_json_is_ascii_and_keys_exist():
  raw = open(DEFS, "rb").read()
  raw.decode("ascii")  # APM reads it as EUC-KR
  keys = open(KEYS).read()
  for p in json.loads(raw)["params"]:
    assert f'{{"{p["name"]}",' in keys, p["name"]
    assert p["min"] <= p["default"] <= p["max"], p["name"]
    assert p["unit"] > 0


def test_dump(tmp_path):
  d = tmp_path / "d"
  d.mkdir()
  (d / "S20Hud").write_text("1")
  (d / "EonClusterHudFps").write_text("7.0")
  (d / "IsLdwEnabled").write_text("garbage")
  out = tmp_path / "backup.json"
  env = dict(os.environ, PARAMS_DIR=str(d), APM_BACKUP=str(out))
  r = subprocess.run([sys.executable, os.path.join(ROOT, "selfdrive", "apilot.py")], env=env, capture_output=True)
  assert r.stdout == b""  # APM parses stdout as the JSON array
  vals = {e["filename"]: e["content"] for e in json.loads(out.read_text())}
  assert vals["S20Hud"] == "1" and vals["EonClusterHudFps"] == "7" and vals["IsLdwEnabled"] == "0"
  assert len(vals) == len(json.load(open(DEFS))["params"])
