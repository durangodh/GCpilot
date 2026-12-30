#!/usr/bin/env python3
"""The road map that junctions.py reads: the roads of Korea, 78 MB, made from OpenStreetMap (ODbL, (c) OpenStreetMap contributors). It is
fetched once from our own release page, by remote_hud.py while 노면 표시 is on, slowly and going on where it was broken off, and only used
when all of it is there: its size and hash are fixed here, so a new map is a new version of this file."""
import hashlib
import http.client
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

DIR = os.environ.get("S20_MAP_DIR", "/data/s20_map")
PATH = os.path.join(DIR, "kr-roads.pmtiles")
SIZE = 81551863
SHA256 = "f731b9b367f17fc59705f0de072a5e8571202809dcf39b298a9ea2759e0145c3"
URL = "https://github.com/durangodh/GCpilot/releases/download/road-map-kr/kr-roads.pmtiles"
BLOCK, RATE = 1 << 16, 1.5e6   # bytes, and bytes a second
FREE = 2 << 30                 # bytes that stay free
AGAIN, AGAIN_MAX = 60., 3600.  # s until it is tried once more


def there():
  try:
    return os.path.getsize(PATH) == SIZE
  except OSError:
    return False


def fetch(url=URL, size=SIZE, sha256=SHA256, path=PATH, rate=RATE):
  """raises OSError or ValueError when it did not work out; what has come stays for the next time"""
  os.makedirs(os.path.dirname(path), exist_ok=True)
  part = path + ".part"
  have = os.path.getsize(part) if os.path.exists(part) else 0
  if have > size:
    os.unlink(part)
    have = 0
  if shutil.disk_usage(os.path.dirname(path)).free < size - have + FREE:
    raise OSError("not enough room")
  if have < size:
    request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    try:
      with urllib.request.urlopen(request, timeout=20) as answer, open(part, "ab" if answer.status == 206 else "wb") as f:
        have, begun, came = have if answer.status == 206 else 0, time.monotonic(), 0
        while have < size and (data := answer.read(min(BLOCK, size - have))):
          f.write(data)
          have, came = have + len(data), came + len(data)
          time.sleep(max(0., came / rate - (time.monotonic() - begun)))
    except http.client.HTTPException as e:
      raise OSError(repr(e)) from e
    if have < size:
      raise OSError(f"broken off at {have} of {size}")
  told = hashlib.sha256()
  with open(part, "rb") as f:
    while data := f.read(1 << 20):
      told.update(data)
    os.fsync(f.fileno())
  if told.hexdigest() != sha256:
    os.unlink(part)
    raise ValueError("another file than it should be")
  os.replace(part, path)


class Keeper:
  """remote_hud's side: has it fetched, in a process of its own, while it is wanted and not there"""
  def __init__(self):
    self.process, self.retry_at, self.wait, self.done = None, 0., AGAIN, False

  def keep(self, wanted, now=None):
    now = time.monotonic() if now is None else now
    if self.process is not None:
      if self.process.poll() is None:
        if not wanted:
          self.process.kill()
          self.process.wait()
          self.process = None
        return
      self.process, self.retry_at, self.wait = None, now + self.wait, min(AGAIN_MAX, 2 * self.wait)
      self.done = there()
    if wanted and not self.done and now >= self.retry_at:
      self.done = there()
      if not self.done:
        try:
          self.process = subprocess.Popen([sys.executable, "-m", "s20.hud.map_file"], stdin=subprocess.DEVNULL)
        except OSError as e:
          print(f"map: {e}", flush=True)
          self.retry_at = now + AGAIN_MAX


def main():
  os.nice(15)
  try:
    fetch()
    print("map: it is there", flush=True)
  except (OSError, ValueError) as e:   # urllib's errors are OSErrors
    print(f"map: {e}", flush=True)


if __name__ == "__main__":
  main()
