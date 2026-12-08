import os, time

from openpilot.common.params import Params
from s20 import timezoned


def test_default_and_env():
  p = Params()
  p.remove("Timezone")
  assert timezoned.zone(p) == "Asia/Seoul"
  old = os.environ.get("TZ")
  try:
    tz = timezoned.apply_env(p)
    assert tz in ("Asia/Seoul", "KST-9")
    assert time.localtime(0).tm_hour == 9  # UTC+9
  finally:
    if old is None:
      os.environ.pop("TZ", None)
    else:
      os.environ["TZ"] = old
    time.tzset()


def test_posix_fallback(monkeypatch):
  monkeypatch.setattr(timezoned, "ZONEINFO", "/nonexistent")
  assert timezoned.tz_env("Asia/Seoul") == "KST-9"


def test_android_set(monkeypatch):
  calls, prop = [], {"v": "GMT"}

  class R:
    def __init__(self, out=b"", rc=0):
      self.stdout, self.returncode = out, rc

  def run(argv, **kw):
    calls.append(argv)
    if argv[-2:] == ["/system/bin/getprop", "persist.sys.timezone"]:
      return R(prop["v"].encode())
    prop["v"] = argv[-1]
    return R()
  monkeypatch.setattr(timezoned.subprocess, "run", run)
  assert timezoned.set_android_zone("Asia/Seoul") and prop["v"] == "Asia/Seoul"
  n = len(calls)
  assert timezoned.set_android_zone("Asia/Seoul") and len(calls) == n + 1  # already set: only read
