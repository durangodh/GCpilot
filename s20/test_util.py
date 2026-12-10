import json

from s20.util import android_argv, write_atomic, write_json


def test_android_argv():
  assert android_argv("/system/bin/sh", "x")[-4:] == ["chroot", "/proc/1/root", "/system/bin/sh", "x"]


def test_write_atomic_text_and_bytes(tmp_path):
  p = str(tmp_path / "a")
  assert write_atomic(p, "1") and open(p).read() == "1"
  assert write_atomic(p, b"\x00\x01") and open(p, "rb").read() == b"\x00\x01"
  assert not (tmp_path / "a.tmp").exists()


def test_write_json_and_errors(tmp_path):
  p = str(tmp_path / "b.json")
  assert write_json(p, {"k": "한"}, ensure_ascii=False) and json.load(open(p)) == {"k": "한"}
  assert not write_json(p, {"k": object()})  # not serializable: the old file stays
  assert json.load(open(p)) == {"k": "한"}
  assert not write_atomic(str(tmp_path / "missing" / "c"), "x")
