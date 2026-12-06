#!/usr/bin/env python3
"""GC web: GC pilot in a browser or the GC web app from another phone or PC on the same Wi-Fi / hotspot,
http://<S20 address>:7000 (user gc, the password the S20 screen shows under 설정 > S20 > GC 웹).

  주행     live road camera (only while someone looks), device state, drive replay with the dashcam video
  설정     every setting of the S20 screen app, with its names, descriptions and ranges (s20/web/catalog.py), changed
           through the same rules (s20/ui/settings_bridge.py); JSON backup and restore
  도구     update (autostart.sh's, as the screen's 업데이트 / 지금 적용), reboot / openpilot restart / full rebuild,
           the Bluetooth remote's buttons
  기록     drive logs (rlog / qlog) with replay, dashcam and screen recordings, M-CAN logs: play, save, delete
  터미널   the tmux session "comma" (APM's tmux log)

Phone actions go to the root loop of s20/android/autostart.sh (/s20share/rootcmd, one word a file), like the screen app's.
Every request needs the password (HTTP Basic); a change also needs the page's own origin and an X-GC-Action header, so
another web page cannot make one."""
import base64
import calendar
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from s20.web import catalog
from s20.web.media import RoadPreview, media_range, read_log, replay_data

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT = int(os.getenv("GCWEB_PORT", "7000"))
SHARE = os.getenv("S20_SHARE", "/s20share")
PASSWORD_FILE = os.path.join(SHARE, "gcweb_password")
USER = "gc"
REALM = "GC Web"
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page.html")
PUBLIC = {  # no password: the app icon and the install manifest
  "/icon-192.png": os.path.join(BASE, "s20", "ui", "app", "res", "mipmap-xxxhdpi", "ic_launcher.png"),
  "/icon-512.png": os.path.join(BASE, "s20", "ui", "app", "logo", "gcpilot.png"),
  "/logo.png": os.path.join(BASE, "s20", "ui", "app", "logo", "gcpilot.png"),
}
MANIFEST = {"name": "GC 웹", "short_name": "GC 웹", "start_url": "/", "display": "standalone",
            "background_color": "#10161e", "theme_color": "#10161e",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "640x640", "type": "image/png"}]}
VIDEO_DIRS = {"road": os.getenv("GCWEB_ROAD_VIDEOS", "/root/videos/road"),     # dashcam (s20cam Recorder)
              "screen": os.getenv("GCWEB_SCREEN_VIDEOS", "/root/videos")}      # the driving screen's record button
MCAN_DIR = os.getenv("S20_MCAN_LOG_DIR", "/root/mcan_logs")
SEGMENT = re.compile(r"(?:[0-9a-f]{8}--[0-9a-f]{10}|\d{4}-\d{2}-\d{2}--\d{2}-\d{2}-\d{2})--\d{1,5}")
LOG_FILES = ("qlog.zst", "rlog.zst", "qlog", "rlog", "qlog.bz2", "rlog.bz2")
VIDEO_NAME = re.compile(r"[\w.-]{1,80}\.mp4")
ROAD_VIDEO_NAME = re.compile(r"(\d{8}_\d{6})\.mp4")
FILE_NAME = re.compile(r"[\w][\w.-]{0,100}")
ACTIONS = {  # POST path -> the X-GC-Action it needs
  "/api/settings": "set-setting", "/api/settings/reset": "reset-setting", "/api/settings/restore": "restore-settings",
  "/api/update": "update", "/api/system": "system", "/api/remote": "remote",
  "/api/logs/delete": "delete-route", "/api/logs/delete-all": "delete-all-routes", "/api/files/delete": "delete-file",
}
MAX_BODY = {"restore-settings": 32768}
SYSTEM_ACTIONS = {"reboot": "재부팅을 요청했습니다.",
                  "restart": "openpilot 을 다시 시작합니다. 20~30초 뒤 다시 연결됩니다.",
                  "rebuild": "전체 재빌드를 요청했습니다. 빌드하는 몇 분 동안 GC 웹이 끊깁니다."}
GESTURES = [["short", "짧게"], ["long", "길게"], ["double", "두 번"]]
PASSWORD_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: typed on another phone


def wall() -> float:
  """the clock of file times and log wall times (not for measuring time spans)"""
  return time.time()  # noqa: TID251


def password(path: str = PASSWORD_FILE) -> str:
  """the web password, made once (readable by the S20 screen app, which shows it)"""
  try:
    with open(path) as f:
      value = f.read().strip()
    if value:
      return value
  except OSError:
    pass
  value = "".join(secrets.choice(PASSWORD_LETTERS) for _ in range(10))
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path + ".tmp", "w") as f:
    f.write(value + "\n")
  os.chmod(path + ".tmp", 0o644)
  os.replace(path + ".tmp", path)
  return value


def read_text(path: str, limit: int = 4096) -> str:
  try:
    with open(path, encoding="utf-8", errors="replace") as f:
      return f.read(limit)
  except OSError:
    return ""


def root_command(action: str, share: str | None = None) -> None:
  """one word to autostart.sh's cmdloop (root, Android side)"""
  d = os.path.join(share or SHARE, "rootcmd")
  tmp = os.path.join(d, f"gcweb{time.time_ns()}.tmp")
  with open(tmp, "w") as f:
    f.write(action)
  os.chmod(tmp, 0o666)
  os.replace(tmp, tmp[:-4] + ".cmd")


# ---------- car / device state ----------

class State:
  """the latest deviceState / selfdriveState / carState / pandaStates, read on a thread of its own"""
  SERVICES = ["deviceState", "selfdriveState", "carState", "pandaStates"]

  def __init__(self, start: bool = True):
    self.lock = threading.Lock()
    self.snap: dict = {"known": False, "started": False, "engaged": False, "moving": False}
    if start:
      threading.Thread(target=self._run, daemon=True, name="gcweb-state").start()

  def _run(self) -> None:
    import openpilot.cereal.messaging as messaging
    sm = messaging.SubMaster(self.SERVICES)  # subscribed once (see s20/glb/bt_remote.py main)
    while True:
      try:
        sm.update(500)
        with self.lock:
          self.snap = self.read(sm)
      except Exception:
        traceback.print_exc()
        time.sleep(1)

  @staticmethod
  def read(sm) -> dict:
    dev_ok = sm.alive["deviceState"]
    dev = sm["deviceState"]
    started = bool(dev_ok and dev.started)
    temps = list(dev.cpuTempC) if dev_ok else []
    car_ok = sm.alive["carState"] and sm.valid["carState"]
    speed = sm["carState"].vEgo if car_ok else None
    sd_ok = sm.alive["selfdriveState"]
    sd = sm["selfdriveState"]
    # while onroad an engagement that cannot be seen counts as engaged: changes that need it off wait
    engaged = started and (not sd_ok or bool(sd.enabled or sd.active))
    pandas = list(sm["pandaStates"]) if sm.alive["pandaStates"] else []
    return {"known": bool(dev_ok), "started": started, "engaged": engaged,
            "moving": started and (speed is None or speed > 0.5),
            "speed": None if speed is None else round(speed * 3.6, 1),
            "ignition": any(p.ignitionLine or p.ignitionCan for p in pandas) if pandas else None,
            "freeSpace": round(dev.freeSpacePercent) if dev_ok else None,
            "memory": int(dev.memoryUsagePercent) if dev_ok else None,
            "cpuTemp": round(max(temps)) if temps else None,
            "alert": (sd.alertText1 or "") if sd_ok and started else ""}

  def get(self) -> dict:
    with self.lock:
      return dict(self.snap)

  def block_reason(self) -> str | None:
    """why a restart / reboot / remote change must wait, or None"""
    s = self.get()
    if s["engaged"]:
      return "오파 인게이지를 해제한 뒤 다시 하세요."
    if s["moving"]:
      return "차를 세우거나 시동을 끈 뒤 다시 하세요."
    return None


# ---------- settings ----------

class Settings:
  def __init__(self, state: State, share: str | None = None, params=None):
    from s20.ui.settings_bridge import SettingsBridge
    if params is None:
      from openpilot.common.params import Params
      params = Params()
    self.state = state
    self.bridge = SettingsBridge(params, os.path.join(share or SHARE, "cmd"))
    self.lock = threading.Lock()

  def rows(self) -> list[dict]:
    return catalog.catalog(self.bridge.values())

  def snapshot(self) -> dict:
    return {"rows": self.rows(), "engaged": self.state.get()["engaged"]}

  def backup(self) -> dict:
    return {"gcpilot": "settings", "saved": int(wall()), "values": {r["key"]: r["value"] for r in self.rows()}}

  def _set(self, row: dict, value, engaged: bool) -> tuple[bool, str]:
    if type(value) is bool:
      value = int(value)
    if type(value) is not int or not row["min"] <= value <= row["max"]:
      return False, f"{row['title']}: 범위 밖의 값입니다."
    v = bool(value) if row["op"] == "put_bool" else value
    return self.bridge.apply({"op": row["op"], "key": row["key"], "value": v}, engaged)

  def set(self, key, value) -> tuple[int, dict]:
    with self.lock:
      row = next((r for r in self.rows() if r["key"] == key), None)
      if row is None:
        return 400, {"output": "바꿀 수 없는 설정입니다."}
      ok, msg = self._set(row, value, self.state.get()["engaged"])
      if not ok:
        return 409, {"output": msg}
      new = next((r for r in self.rows() if r["key"] == key), row)
      return 200, {"output": msg or ("저장했습니다. openpilot 이 다시 시작됩니다." if row.get("restart") else "저장했습니다."),
                   "row": new}

  def reset(self, key) -> tuple[int, dict]:
    with self.lock:
      row = next((r for r in self.rows() if r["key"] == key), None)
      if row is None or row["op"] != "put_extra":
        return 400, {"output": "기본값이 없는 설정입니다."}
      ok, msg = self.bridge.apply({"op": "reset_extra", "key": key}, self.state.get()["engaged"])
      new = next((r for r in self.rows() if r["key"] == key), row)
      return (200 if ok else 409), {"output": msg or "기본값으로 되돌렸습니다.", "row": new}

  def restore(self, payload: dict) -> tuple[int, dict]:
    values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
    if not isinstance(values, dict) or not values:
      return 400, {"output": "GC 웹에서 받은 설정 백업 파일을 고르세요."}
    with self.lock:
      engaged = self.state.get()["engaged"]
      changed, failed = 0, []
      rows = {r["key"]: r for r in self.rows()}
      for key, value in values.items():
        row = rows.get(key)
        if row is None or value is None or value == row["value"]:
          continue
        ok, _ = self._set(row, value, engaged)
        if ok:
          changed += 1
        else:
          failed.append(row["title"])
    out = f"{changed}개 바꿨습니다."
    if failed:
      out += " 못 바꾼 설정: " + ", ".join(failed[:8]) + (" 외" if len(failed) > 8 else "")
    return 200, {"output": out}


# ---------- drive logs ----------

def log_root() -> str:
  from openpilot.common.hardware.hw import Paths
  return Paths.log_root()


def _segment_files(path: str) -> list[dict]:
  out = []
  for name in LOG_FILES:
    p = os.path.join(path, name)
    try:
      st = os.lstat(p)
    except OSError:
      continue
    if stat.S_ISREG(st.st_mode):
      out.append({"name": name, "size": st.st_size})
  return out


def routes(started: bool, root: str | None = None, limit: int = 60) -> list[dict]:
  """the drives (newest first), each with its finished segments; a segment still being written (rlog.lock while
  onroad) is left out. Offroad a lock is left from a power cut: that segment is shown as it is."""
  root = root or log_root()
  found: dict[str, list] = {}
  try:
    with os.scandir(root) as it:
      for e in it:
        if SEGMENT.fullmatch(e.name) and e.is_dir(follow_symlinks=False):
          found.setdefault(e.name.rsplit("--", 1)[0], []).append(e)
  except OSError:
    return []
  out = []
  for route, entries in found.items():
    segs = []
    for e in sorted(entries, key=lambda e: int(e.name.rsplit("--", 1)[1])):
      locked = os.path.exists(os.path.join(e.path, "rlog.lock"))
      if locked and started:
        continue
      files = _segment_files(e.path)
      if files:
        segs.append({"name": e.name, "n": int(e.name.rsplit("--", 1)[1]), "files": files})
    if segs:
      times = []
      for e in entries:
        try:
          times.append(e.stat(follow_symlinks=False).st_mtime)
        except OSError:
          pass
      out.append({"route": route, "start": int(min(times)) - 60 if times else 0, "end": int(max(times)) if times else 0,
                  "segments": segs})
  out.sort(key=lambda r: (r["end"], r["route"]), reverse=True)
  return out[:limit]


def open_log(segment: str, filename: str, root: str | None = None):
  if not SEGMENT.fullmatch(segment) or filename not in LOG_FILES:
    raise FileNotFoundError(segment)
  d = os.open(os.path.join(root or log_root(), segment), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
  try:
    fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
  finally:
    os.close(d)
  f = os.fdopen(fd, "rb")
  if not stat.S_ISREG(os.fstat(fd).st_mode):
    f.close()
    raise FileNotFoundError(filename)
  return f


def delete_routes(names: list[str] | None, started: bool, root: str | None = None) -> tuple[int, str]:
  """remove whole drives (all their segments); None: all of them. Never one being written while onroad."""
  root = root or log_root()
  by_route: dict[str, list[str]] = {}
  try:
    for n in os.listdir(root):
      if SEGMENT.fullmatch(n) and os.path.isdir(os.path.join(root, n)) and not os.path.islink(os.path.join(root, n)):
        by_route.setdefault(n.rsplit("--", 1)[0], []).append(n)
  except OSError:
    return 503, "로그 폴더를 읽지 못했습니다."
  wanted = list(by_route) if names is None else names
  deleted = skipped = 0
  for route in wanted:
    segs = by_route.get(route)
    if not segs:
      if names is not None:
        return 404, "그 주행이 없습니다."
      continue
    if started and any(os.path.exists(os.path.join(root, s, "rlog.lock")) for s in segs):
      if names is not None:
        return 409, "지금 기록 중인 주행입니다. 시동을 끈 뒤 지우세요."
      skipped += 1
      continue
    for s in segs:
      shutil.rmtree(os.path.join(root, s), ignore_errors=True)
    deleted += 1
  return 200, f"주행 {deleted}개를 지웠습니다." + (f" 기록 중인 주행 {skipped}개는 남겼습니다." if skipped else "")


def road_video_at(wall: float, folder: str | None = None, now: float | None = None) -> tuple[str, float] | None:
  """the dashcam file (one a minute, named by the phone's local start time) that has the moment `wall` (UTC epoch):
  (name, its start as UTC epoch). The phone's time zone comes from each file's own end time (mtime, a minute after
  the name for a whole file), rounded to 15 minutes, so the chroot's time zone does not matter."""
  folder = folder or VIDEO_DIRS["road"]
  now = wall() if now is None else now
  try:
    names = os.listdir(folder)
  except OSError:
    return None
  for n in names:
    m = ROAD_VIDEO_NAME.fullmatch(n)
    if not m:
      continue
    try:
      named = calendar.timegm(time.strptime(m.group(1), "%Y%m%d_%H%M%S"))
      mtime = os.stat(os.path.join(folder, n)).st_mtime
    except (OSError, ValueError):
      continue
    if now - mtime < 3:
      continue  # still being written: not playable yet
    start = named - round((named - (mtime - 60)) / 900) * 900
    if start - 1 <= wall < start + 61:
      return n, start
  return None


# ---------- videos and other files ----------

def screen_recording_now() -> str:
  lines = read_text(os.path.join(SHARE, "rec.txt")).split()
  return os.path.basename(lines[1]) if len(lines) > 1 else ""


def list_files(kind: str, now: float | None = None, limit: int = 400) -> list[dict]:
  now = wall() if now is None else now
  folder = MCAN_DIR if kind == "mcan" else VIDEO_DIRS[kind]
  pattern = FILE_NAME if kind == "mcan" else VIDEO_NAME
  busy = screen_recording_now() if kind == "screen" else ""
  out = []
  try:
    with os.scandir(folder) as it:
      for e in it:
        if not pattern.fullmatch(e.name) or not e.is_file(follow_symlinks=False):
          continue
        st = e.stat(follow_symlinks=False)
        out.append({"name": e.name, "size": st.st_size, "time": int(st.st_mtime),
                    "busy": e.name == busy or now - st.st_mtime < 3})
  except OSError:
    return []
  out.sort(key=lambda f: f["time"], reverse=True)
  return out[:limit]


def file_path(kind: str, name: str) -> str | None:
  if kind not in ("road", "screen", "mcan"):
    return None
  pattern = FILE_NAME if kind == "mcan" else VIDEO_NAME
  if not isinstance(name, str) or not pattern.fullmatch(name):
    return None
  return os.path.join(MCAN_DIR if kind == "mcan" else VIDEO_DIRS[kind], name)


# ---------- software ----------

def git(*args: str, timeout: float = 5) -> str:
  r = subprocess.run(["git", "-C", BASE, *args], capture_output=True, text=True, timeout=timeout,
                     env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
  return r.stdout.strip() if r.returncode == 0 else ""


def build_state(share: str | None = None) -> str:
  """launch_s20.sh's last build, as the S20 screen shows it (SettingsView.buildState)"""
  share = share or SHARE
  b = read_text(os.path.join(share, "building.txt")).strip().split("\n")
  if len(b) > 1 and b[0]:
    return f"진행 중 {b[1].strip()}%"
  d = read_text(os.path.join(share, "built.txt")).split()
  built = int(d[0]) if len(d) > 1 and d[0].isdigit() else 0
  e = read_text(os.path.join(share, "op_error.txt")).split("\n")
  if len(e) > 1 and e[1].startswith("[build]") and e[0].strip().isdigit() and int(e[0].strip()) > built:
    c = e[1][7:].strip()
    return "실패" + (f" ({c[:7]})" if len(c) >= 7 else "") + " — 터미널 메뉴에서 확인"
  if len(d) < 2 or len(d[1]) < 7:
    return "기록 없음"
  return d[1][:7] + " 완료" + (time.strftime(" %m-%d %H:%M", time.localtime(built)) if built else "")


def software(share: str | None = None) -> dict:
  share = share or SHARE
  r = read_text(os.path.join(share, "update_result.txt")).strip()
  at, _, msg = r.partition(" ")
  if not at.isdigit():
    at, msg = "0", r
  return {"branch": git("symbolic-ref", "--quiet", "--short", "HEAD") or "(분리됨)",
          "commit": git("rev-parse", "--short", "HEAD"),
          "date": git("log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M"),
          "update": {"at": int(at), "message": msg}, "build": build_state(share)}


# ---------- Bluetooth remote ----------

def remote_snapshot() -> dict:
  from s20.glb.bt_remote import mappings
  from s20.glb.params import Params as GlbParams
  p = GlbParams()
  text = lambda k: (p.get(k, encoding="utf-8") or "").strip()  # noqa: E731
  return {"enabled": p.get_bool("BtRemoteEnabled"), "device": text("BtRemoteDevice"), "status": text("BtRemoteStatus"),
          "learning": bool(text("BtRemoteLearn")), "mapping": mappings(text("BtRemoteMapping")),
          "actions": catalog.remote_actions(), "gestures": GESTURES}


def remote_change(payload: dict, state: State, bridge) -> tuple[int, str]:
  from s20.glb.bt_remote import TOKEN, mappings
  from s20.glb.hud_remote import ALL_COMMANDS
  from s20.glb.params import Params as GlbParams
  op = payload.get("op")
  engaged = state.get()["engaged"]
  if op == "learn":
    action, gesture = payload.get("action"), payload.get("gesture")
    if action not in ALL_COMMANDS or gesture not in [g for g, _ in GESTURES]:
      return 400, "기능과 누르는 방법을 고르세요."
    ok, msg = bridge.apply({"op": "remote_learn", "value": f"{action}|{gesture}"}, engaged)
    return (200, "리모컨 버튼을 누르세요 (P단 정차 또는 시동 끈 상태).") if ok else (409, msg)
  if op == "learn_cancel":
    bridge.apply({"op": "remote_learn_cancel"}, engaged)
    return 200, "학습을 취소했습니다."
  reason = state.block_reason()
  if reason:
    return 409, reason
  if op == "clear":
    bridge.apply({"op": "remote_clear"}, engaged)
    return 200, "배운 버튼을 모두 지웠습니다."
  if op != "set":
    return 400, "잘못된 요청입니다."
  slot, action = payload.get("slot"), payload.get("action")
  if not isinstance(slot, str) or not TOKEN.fullmatch(slot) or action not in ("", *ALL_COMMANDS):
    return 400, "버튼과 기능을 확인하세요."
  p = GlbParams()
  mapping = mappings((p.get("BtRemoteMapping", encoding="utf-8") or "").strip())
  if (p.get("BtRemoteLearn", encoding="utf-8") or "").strip() or mapping.get(slot, "") != payload.get("previous", ""):
    return 409, "리모컨 설정이 바뀌었거나 학습 중입니다. 새로고침하세요."
  if action:
    if slot not in mapping and len(mapping) >= 96:
      return 400, "더 배정할 수 없습니다."
    mapping[slot] = action
  else:
    mapping.pop(slot, None)
  p.put("BtRemoteMapping", json.dumps(mapping, separators=(",", ":")))
  return 200, "저장했습니다."


# ---------- HTTP ----------

class Server(ThreadingHTTPServer):
  daemon_threads = True
  allow_reuse_address = True

  def __init__(self, address, secret: str, state: State | None = None, settings: Settings | None = None):
    super().__init__(address, Handler)
    self.authorization = b"Basic " + base64.b64encode(f"{USER}:{secret}".encode())
    self.state = state or State()
    self.settings = settings or Settings(self.state)
    self.preview = RoadPreview()
    self.page: tuple[float, bytes] | None = None
    threading.Thread(target=self._expire, daemon=True, name="gcweb-preview").start()

  def _expire(self) -> None:
    while True:
      time.sleep(1)
      self.preview.expire()

  def page_bytes(self) -> bytes:
    mtime = os.path.getmtime(PAGE_FILE)
    if self.page is None or self.page[0] != mtime:
      with open(PAGE_FILE, "rb") as f:
        self.page = (mtime, f.read())
    return self.page[1]


class Handler(BaseHTTPRequestHandler):
  server: Server
  timeout = 15
  protocol_version = "HTTP/1.1"
  CSP = ("default-src 'self'; img-src 'self' blob: data:; media-src 'self'; style-src 'self' 'unsafe-inline'; " +
         "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

  def log_message(self, *_args):
    pass

  def begin(self, status: int, mime: str, size: int, attachment: str | None = None, headers=()) -> None:
    self.send_response(status)
    self.send_header("Content-Type", mime)
    self.send_header("Content-Length", str(size))
    self.send_header("Cache-Control", "no-store")
    self.send_header("X-Content-Type-Options", "nosniff")
    self.send_header("X-Frame-Options", "DENY")
    self.send_header("Referrer-Policy", "no-referrer")
    if mime.startswith("text/html"):
      self.send_header("Content-Security-Policy", self.CSP)
    for k, v in headers:
      self.send_header(k, v)
    if attachment:
      self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
    self.end_headers()

  def send_body(self, body: bytes, mime: str, status: int = 200, attachment: str | None = None) -> None:
    self.begin(status, mime, len(body), attachment)
    if self.command != "HEAD":
      self.wfile.write(body)

  def send_json(self, data, status: int = 200, attachment: str | None = None) -> None:
    self.send_body(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status, attachment)

  def authorized(self) -> bool:
    if hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.authorization):
      return True
    self.close_connection = True  # a request body (POST) is not read
    self.send_response(401)
    self.send_header("WWW-Authenticate", f'Basic realm="{REALM}", charset="UTF-8"')
    self.send_header("Content-Length", "0")
    self.end_headers()
    return False

  # GET

  def do_HEAD(self):
    self.do_GET()

  def do_GET(self):
    path = urlsplit(self.path).path
    if path == "/manifest.webmanifest":
      return self.send_body(json.dumps(MANIFEST, ensure_ascii=False).encode(), "application/manifest+json")
    if path in PUBLIC:
      try:
        with open(PUBLIC[path], "rb") as f:
          return self.send_body(f.read(), "image/png")
      except OSError:
        return self.send_error(404)
    if not self.authorized():
      return
    try:
      self.get(path, parse_qs(urlsplit(self.path).query))
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
      pass
    except Exception as e:
      traceback.print_exc()
      self.send_json({"output": f"오류: {e}"}, 503)

  def get(self, path: str, query: dict) -> None:
    srv = self.server
    if path == "/":
      return self.send_body(srv.page_bytes(), "text/html; charset=utf-8")
    if path == "/api/device.json":
      return self.send_json(srv.state.get())
    if path == "/api/settings.json":
      return self.send_json(srv.settings.snapshot())
    if path == "/api/settings-backup.json":
      return self.send_json(srv.settings.backup(), attachment=time.strftime("gcpilot-settings-%Y%m%d-%H%M.json"))
    if path == "/api/software.json":
      return self.send_json(software())
    if path == "/api/remote.json":
      return self.send_json(remote_snapshot())
    if path == "/api/tmux.json":
      try:
        r = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", "comma", "-S", "-400"], capture_output=True,
                           text=True, timeout=5, errors="replace")
        out = r.stdout.rstrip() if r.returncode == 0 else "tmux 세션이 없습니다 (openpilot 이 tmux 없이 실행 중)."
      except (OSError, subprocess.TimeoutExpired):
        out = "tmux 를 실행하지 못했습니다."
      return self.send_json({"output": out})
    if path == "/api/logs.json":
      return self.send_json(routes(srv.state.get()["started"]))
    if path == "/api/files.json":
      return self.send_json({k: list_files(k) for k in ("road", "screen", "mcan")})
    if path == "/api/road.jpg":
      try:
        frame = srv.preview.frame()
      except (ImportError, OSError, RuntimeError, ValueError):
        frame = None
      if frame is None:
        return self.send_json({"output": "전방 카메라 대기 중"}, 503)
      return self.send_body(frame[0], frame[1])
    m = re.fullmatch(r"/api/replay/([\w-]+)", path)
    if m:
      return self.replay(m.group(1))
    m = re.fullmatch(r"/logs/([\w-]+)/([\w.]+)", path)
    if m:
      try:
        f = open_log(m.group(1), m.group(2))
      except OSError:
        return self.send_error(404)
      with f:
        return self.send_file(f, "application/octet-stream", f"{m.group(1)}--{m.group(2)}")
    m = re.fullmatch(r"/files/(road|screen|mcan)/([^/]+)", path)
    if m:
      p = file_path(m.group(1), m.group(2))
      try:
        if p is None:
          raise FileNotFoundError
        f = open(p, "rb")
      except OSError:
        return self.send_error(404)
      with f:
        video = m.group(1) != "mcan"
        save = "save" in query or not video
        return self.send_file(f, "video/mp4" if video else "application/octet-stream", m.group(2) if save else None)
    self.send_error(404)

  def replay(self, segment: str) -> None:
    if not SEGMENT.fullmatch(segment):
      return self.send_error(404)
    for name in LOG_FILES:
      try:
        f = open_log(segment, name)
      except OSError:
        continue
      try:
        with f:
          data = replay_data(read_log(f))
      except (ImportError, OSError, ValueError, RuntimeError) as e:
        return self.send_json({"output": f"이 구간을 읽지 못했습니다: {e}"}, 503)
      video = road_video_at(data["wallTime"]) if data.get("wallTime") else None
      if video:
        data["video"] = "/files/road/" + video[0]
        data["videoOffset"] = round(video[1] - data["wallTime"], 2)
      return self.send_json(data)
    self.send_json({"output": "이 구간에 로그 파일이 없습니다."}, 404)

  def send_file(self, f, mime: str, attachment: str | None) -> None:
    size = os.fstat(f.fileno()).st_size
    header = self.headers.get("Range")
    headers = [("Accept-Ranges", "bytes")]
    try:
      start, end = media_range(header, size)
    except ValueError:
      self.begin(416, mime, 0, headers=headers + [("Content-Range", f"bytes */{size}")])
      return
    if header:
      headers.append(("Content-Range", f"bytes {start}-{end - 1}/{size}"))
    self.begin(206 if header else 200, mime, end - start, attachment, headers)
    if self.command == "HEAD":
      return
    f.seek(start)
    left = end - start
    while left:
      chunk = f.read(min(256 * 1024, left))
      if not chunk:
        break
      self.wfile.write(chunk)
      left -= len(chunk)

  # POST

  def do_POST(self):
    self.close_connection = True  # small and rare: no keep-alive, so an unread body never confuses the next request
    if not self.authorized():
      return
    path = urlsplit(self.path).path
    action = ACTIONS.get(path)
    if action is None:
      return self.send_error(404)
    host, origin = self.headers.get("Host"), self.headers.get("Origin")
    if (not host or origin != "http://" + host or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin")
        or self.headers.get("X-GC-Action") != action):
      return self.send_json({"output": "GC 웹 화면에서 하세요."}, 403)
    length = self.headers.get("Content-Length", "")
    if not length.isdigit() or not 0 < int(length) <= MAX_BODY.get(action, 2048):
      return self.send_json({"output": "잘못된 요청입니다."}, 400)
    try:
      payload = json.loads(self.rfile.read(int(length)))
    except (ValueError, UnicodeError):
      payload = None
    if not isinstance(payload, dict):
      return self.send_json({"output": "잘못된 요청입니다."}, 400)
    try:
      status, result = self.post(action, payload)
    except Exception as e:
      traceback.print_exc()
      status, result = 503, {"output": f"오류: {e}"}
    self.send_json(result if isinstance(result, dict) else {"output": result}, status)

  def post(self, action: str, p: dict):
    srv = self.server
    state = srv.state
    if action == "set-setting":
      return srv.settings.set(p.get("key"), p.get("value"))
    if action == "reset-setting":
      return srv.settings.reset(p.get("key"))
    if action == "restore-settings":
      return srv.settings.restore(p)
    if action == "update":
      now = p.get("now") is True
      if now:
        reason = state.block_reason()
        if reason:
          return 409, reason
      root_command("update_now" if now else "update")
      return 200, {"output": "업데이트 확인 후 바로 적용합니다..." if now else "업데이트 확인 중...", "asked": int(wall())}
    if action == "system":
      what = p.get("action")
      if what not in SYSTEM_ACTIONS:
        return 400, "잘못된 요청입니다."
      reason = state.block_reason()
      if reason:
        return 409, reason
      root_command(what)
      return 200, SYSTEM_ACTIONS[what]
    if action == "remote":
      return remote_change(p, state, srv.settings.bridge)
    if action == "delete-route":
      route = p.get("route")
      if not isinstance(route, str) or not SEGMENT.fullmatch(route + "--0"):
        return 400, "지울 주행을 목록에서 고르세요."
      return delete_routes([route], state.get()["started"])
    if action == "delete-all-routes":
      return delete_routes(None, state.get()["started"])
    if action == "delete-file":
      kind, name = p.get("kind"), p.get("name")
      path = file_path(kind, name)
      if path is None:
        return 400, "지울 파일을 목록에서 고르세요."
      busy = next((f["busy"] for f in list_files(kind) if f["name"] == name), None)
      if busy is None:
        return 404, "그 파일이 없습니다."
      if busy:
        return 409, "기록 중인 파일입니다."
      os.remove(path)
      return 200, "지웠습니다."
    return 400, "잘못된 요청입니다."


def main():
  while True:  # the manager does not start a dead process again: keep trying (port still taken after a restart, ...)
    try:
      with Server(("0.0.0.0", PORT), password()) as srv:
        print(f"gcweb: http://<S20>:{PORT}")
        srv.serve_forever()
    except Exception:
      traceback.print_exc()
      time.sleep(5)


if __name__ == "__main__":
  main()
