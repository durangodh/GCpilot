#!/usr/bin/env python3
"""GC web on the phone ROM: GC pilot in a browser or the GC web app from another phone or PC on the same Wi-Fi /
hotspot, http://<phone address>:7000 (user gc, the password the phone shows under 설정 > 네트워크 > GC 웹).

  주행     live road camera (only while someone looks), device state
  설정     every setting of the phone's settings panels (옵션, UI 설정, 크루즈, NOO, 허드) with their Korean names,
           descriptions, choices and ranges (s20/web/catalog.py reads them from the screen's own source); JSON backup
           and restore
  도구     software update as 설정 > 소프트웨어 (check, download, install by rebooting), reboot, onroad restart,
           full rebuild (as 설정 > 장치), the Bluetooth remote's buttons (as 설정 > NOO)
  기록     drive logs (rlog / qlog, the segment's camera files) with replay, the screen recordings: play, save, delete;
           the drive summary for an AI agent (/api/summary.json, s20/web/summary.py)
  터미널   checks (panda, car, version, storage) and typed commands (s20/web/shell.py); the tmux session "comma" when
           openpilot runs in one
  음성     the GC web app's microphone: open a menu, find a setting and read it, change it (voice.py)

Every request needs the password (HTTP Basic); a change also needs the page's own origin and an X-GC-Action header, so
another web page cannot make one."""
import base64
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
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from s20.web import catalog, shell, summary, voice
from s20.web.media import RoadPreview, media_range, read_log, replay_data

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT = int(os.getenv("GCWEB_PORT", "7000"))
# the little cores (Snapdragon 865: 0-3) and a low priority: controlsd, card, plannerd, radard and modeld run on 4, 5 and 7
# and must not wait for GC web's work, such as reading a whole log for the replay
BACKGROUND_CORES = {0, 1, 2, 3}
BACKGROUND_NICE = 10
HEAVY_NICE = 19
PASSWORD_KEY = "GcWebPassword"
USER = "gc"
REALM = "GC Web"
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page.html")
LOGO = os.path.join(BASE, "selfdrive", "assets", "images", "spinner_gc.png")
PUBLIC = {"/icon-192.png": LOGO, "/icon-512.png": LOGO, "/logo.png": LOGO}  # no password: icon and install manifest
MANIFEST = {"name": "GC 웹", "short_name": "GC 웹", "start_url": "/", "display": "standalone",
            "background_color": "#10161e", "theme_color": "#10161e",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}
SEGMENT = re.compile(r"(?:[0-9a-f]{8}--[0-9a-f]{10}|\d{4}-\d{2}-\d{2}--\d{2}-\d{2}-\d{2})--\d{1,5}")
LOG_FILES = ("qlog.zst", "rlog.zst", "qlog", "rlog", "qlog.bz2", "rlog.bz2")
SEGMENT_FILES = LOG_FILES + ("qcamera.ts", "fcamera.hevc", "ecamera.hevc")
VIDEO_NAME = re.compile(r"[\w.-]{1,80}\.mp4")
ACTIONS = {  # POST path -> the X-GC-Action it needs
  "/api/settings": "set-setting", "/api/settings/reset": "reset-setting", "/api/settings/restore": "restore-settings",
  "/api/update": "update", "/api/system": "system", "/api/remote": "remote",
  "/api/logs/delete": "delete-route", "/api/logs/delete-all": "delete-all-routes", "/api/files/delete": "delete-file",
  "/api/voice": "voice", "/api/map-key": "map-key", "/api/shell": "shell",
}
MAX_BODY = {"restore-settings": 32768, "voice": 4096, "shell": 16384}
SYSTEM_ACTIONS = {"reboot": "재부팅을 요청했습니다.",
                  "restart": "openpilot 주행 프로세스를 다시 시작합니다.",
                  "rebuild": "빌드 파일을 지우고 재부팅합니다. 다음 시작 때 처음부터 빌드합니다 (몇 분)."}
SUMMARY_LOCK = threading.Lock()  # one drive summary at a time (it reads whole logs)
PASSWORD_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: typed on another phone


def wall() -> float:
  """the clock of file times and log wall times (not for measuring time spans)"""
  return time.time()  # noqa: TID251


def get_params():
  from openpilot.common.params import Params
  return Params()


def password(params=None) -> str:
  """the web password, made once (the phone's settings show it: 설정 > 네트워크 > GC 웹)"""
  params = params or get_params()
  value = (params.get(PASSWORD_KEY) or "").strip()
  if not value:
    value = "".join(secrets.choice(PASSWORD_LETTERS) for _ in range(10))
    params.put(PASSWORD_KEY, value)
  return value


def read_text(path: str, limit: int = 4096) -> str:
  try:
    with open(path, encoding="utf-8", errors="replace") as f:
      return f.read(limit)
  except OSError:
    return ""


def param_str(params, key: str) -> str:
  try:
    v = params.get(key)
  except Exception:
    return ""
  if v is None:
    return ""
  return v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)


def param_bool(params, key: str) -> bool:
  try:
    return bool(params.get_bool(key))
  except Exception:
    return False


# ---------- car / device state ----------

class State:
  """the latest deviceState / selfdriveState / carState / pandaStates, read on a thread of its own"""
  SERVICES = ["deviceState", "selfdriveState", "carState", "pandaStates"]

  def __init__(self, start: bool = True):
    self.lock = threading.Lock()
    self.snap: dict = {"known": False, "started": False, "engaged": False, "moving": False, "parked": False}
    if start:
      threading.Thread(target=self._run, daemon=True, name="gcweb-state").start()

  def _run(self) -> None:
    from s20.compat import SubMaster
    sm = SubMaster(self.SERVICES)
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
    usage = list(dev.cpuUsagePercent) if dev_ok else []
    car_ok = sm.alive["carState"] and sm.valid["carState"]
    car = sm["carState"]
    speed = car.vEgo if car_ok else None
    sd_ok = sm.alive["selfdriveState"]
    sd = sm["selfdriveState"]
    # while onroad an engagement that cannot be seen counts as engaged: changes that need it off wait
    engaged = started and (not sd_ok or bool(sd.enabled or sd.active))
    pandas = list(sm["pandaStates"]) if sm.alive["pandaStates"] else []
    parked = bool(car_ok and car.canValid and car.standstill and str(car.gearShifter) == "park")
    return {"known": bool(dev_ok), "started": started, "engaged": engaged,
            "moving": started and (speed is None or speed > 0.5),
            "parked": parked or not started,  # the NOO panel's remote learning: offroad, or stopped in P
            "speed": None if speed is None else round(speed * 3.6, 1),
            "ignition": any(p.ignitionLine or p.ignitionCan for p in pandas) if pandas else None,
            "freeSpace": round(dev.freeSpacePercent) if dev_ok else None,
            "memory": int(dev.memoryUsagePercent) if dev_ok else None,
            # the hottest core (what openpilot's overheat alert goes by) and the cores' mean, as the HUD shows it
            "cpuTemp": round(max(temps)) if temps else None,
            "cpuTempAvg": round(sum(temps) / len(temps)) if temps else None,
            "cpuUsage": int(sum(usage) / len(usage)) if usage else None,  # the cores' mean, as the HUD shows it
            "alert": (sd.alertText1 or "") if sd_ok and started else ""}

  def get(self) -> dict:
    with self.lock:
      return dict(self.snap)

  def block_reason(self) -> str | None:
    """why a reboot / restart must wait, or None (the settings screen asks to disengage first too)"""
    s = self.get()
    if s["engaged"]:
      return "오파 인게이지를 해제한 뒤 다시 하세요."
    if s["moving"]:
      return "차를 세우거나 시동을 끈 뒤 다시 하세요."
    return None


# ---------- settings ----------

class Settings:
  """the settings panels' values, read and written as the settings screen does (ParamControl: on / off,
  HudChoice / HudStepper: the number)"""

  def __init__(self, state: State, params=None, rows_fn=None):
    self.state = state
    self.params = params if params is not None else get_params()
    self.rows_fn = rows_fn or catalog.screen_rows
    self.lock = threading.Lock()

  def read(self, row: dict):
    try:
      v = self.params.get(row["key"], return_default=True)
    except TypeError:
      v = self.params.get(row["key"])
    except Exception:
      return None
    if isinstance(v, bytes):
      v = v.decode("utf-8", "replace")
    if isinstance(v, bool):
      return int(v)
    if isinstance(v, (int, float)):
      return int(round(v))
    if isinstance(v, str):
      try:
        return int(round(float(v.strip())))
      except ValueError:
        return None
    return None

  def rows(self) -> list[dict]:
    out = []
    for row in self.rows_fn():
      r = dict(row)
      if r["kind"] == "bool":
        r.update(min=0, max=1)
      elif r["kind"] == "choice":
        values = [v for v, _ in r["choices"]]
        r.update(min=min(values), max=max(values))
      if r["kind"] == "stepper":
        r["format"] = {"pattern": "%d" + r.get("unit", "").replace("%", "%%"), "div": 1.0}
      r["value"] = self.read(r)
      if r["kind"] == "bool" and r["value"] is None:
        r["value"] = 0
      r["default"] = self.default(r["key"])
      r["locked"] = param_bool(self.params, r["key"] + "Lock")
      out.append(r)
    return out

  def default(self, key: str) -> int | None:
    try:
      d = self.params.get_default_value(key)
    except Exception:
      return None
    if isinstance(d, bytes):
      d = d.decode("utf-8", "replace")
    try:
      return int(round(float(d)))
    except (TypeError, ValueError):
      return None

  def snapshot(self) -> dict:
    return {"rows": self.rows(), "engaged": self.state.get()["engaged"]}

  def backup(self) -> dict:
    return {"gcpilot": "settings", "saved": int(wall()), "values": {r["key"]: r["value"] for r in self.rows()}}

  @staticmethod
  def valid(row: dict, value) -> bool:
    if type(value) is not int:
      return False
    if row["kind"] == "choice":
      return value in [v for v, _ in row["choices"]]
    if row["kind"] == "stepper":
      return row["min"] <= value <= row["max"]  # the screen's stepper moves from the current value, on any number
    return value in (0, 1)

  def write(self, key: str, value: int, kind: str) -> None:
    if kind == "bool":
      self.params.put_bool(key, bool(value))
      return
    try:
      self.params.put(key, int(value))
    except TypeError:  # a BOOL key behind a two-choice row
      self.params.put_bool(key, bool(value))

  def _set(self, row: dict, value, state: dict) -> tuple[bool, str]:
    if type(value) is bool:
      value = int(value)
    if not self.valid(row, value):
      return False, f"{row['title']}: 고를 수 없는 값입니다."
    if row.get("locked"):
      return False, f"{row['title']}: 잠긴 설정입니다."
    if row.get("restart") and state["engaged"]:
      return False, f"{row['title']}: 바꾸면 openpilot 이 다시 시작됩니다. 인게이지를 해제한 뒤 바꾸세요."
    self.write(row["key"], value, row["kind"])
    if row.get("restart") and state["started"]:
      self.params.put_bool("OnroadCycleRequested", True)  # as the Options panel's restartOnChange
    return True, ""

  def set(self, key, value) -> tuple[int, dict]:
    with self.lock:
      row = next((r for r in self.rows() if r["key"] == key), None)
      if row is None:
        return 400, {"output": "바꿀 수 없는 설정입니다."}
      ok, msg = self._set(row, value, self.state.get())
      if not ok:
        return 409, {"output": msg}
      new = next((r for r in self.rows() if r["key"] == key), row)
      return 200, {"output": "저장했습니다. openpilot 이 다시 시작됩니다." if row.get("restart") and self.state.get()["started"]
                   else "저장했습니다.", "row": new}

  def reset(self, key) -> tuple[int, dict]:
    with self.lock:
      row = next((r for r in self.rows() if r["key"] == key), None)
      if row is None:
        return 400, {"output": "기본값이 없는 설정입니다."}
      value = self.default(key)
      if value is None:
        return 400, {"output": "기본값이 없는 설정입니다."}
      ok, msg = self._set(row, value, self.state.get())
      new = next((r for r in self.rows() if r["key"] == key), row)
      return (200 if ok else 409), {"output": msg or "기본값으로 되돌렸습니다.", "row": new}

  def restore(self, payload: dict) -> tuple[int, dict]:
    values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
    if not isinstance(values, dict) or not values:
      return 400, {"output": "GC 웹에서 받은 설정 백업 파일을 고르세요."}
    with self.lock:
      state = self.state.get()
      changed, failed = 0, []
      rows = {r["key"]: r for r in self.rows()}
      for key, value in values.items():
        row = rows.get(key)
        if row is None or value is None or value == row["value"]:
          continue
        ok, _ = self._set(row, value, state)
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
  from openpilot.system.hardware.hw import Paths
  return Paths.log_root()


def _segment_files(path: str) -> list[dict]:
  out = []
  for name in SEGMENT_FILES:
    p = os.path.join(path, name)
    try:
      st = os.lstat(p)
    except OSError:
      continue
    if stat.S_ISREG(st.st_mode):
      out.append({"name": name, "size": st.st_size, "time": int(st.st_mtime)})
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
        # time: when the segment was saved (its newest file's last write), shown in the page in place of its minute number
        segs.append({"name": e.name, "n": int(e.name.rsplit("--", 1)[1]), "time": max(f["time"] for f in files), "files": files})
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
  if not SEGMENT.fullmatch(segment) or filename not in SEGMENT_FILES:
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


# ---------- screen recordings ----------

def screen_dir() -> str:
  """the driving screen's record button (selfdrive/ui/qt/screenrecorder: ~/.comma/media/0/videos)"""
  from openpilot.system.hardware.hw import Paths
  return os.getenv("GCWEB_SCREEN_VIDEOS", os.path.join(Paths.comma_home(), "media", "0", "videos"))


def list_files(kind: str = "screen", now: float | None = None, limit: int = 400, folder: str | None = None) -> list[dict]:
  now = wall() if now is None else now
  out = []
  try:
    with os.scandir(folder or screen_dir()) as it:
      for e in it:
        if not VIDEO_NAME.fullmatch(e.name) or not e.is_file(follow_symlinks=False):
          continue
        st = e.stat(follow_symlinks=False)
        out.append({"name": e.name, "size": st.st_size, "time": int(st.st_mtime), "busy": now - st.st_mtime < 3})
  except OSError:
    return []
  out.sort(key=lambda f: f["time"], reverse=True)
  return out[:limit]


def file_path(kind: str, name: str, folder: str | None = None) -> str | None:
  if kind != "screen" or not isinstance(name, str) or not VIDEO_NAME.fullmatch(name):
    return None
  return os.path.join(folder or screen_dir(), name)


# ---------- software (설정 > 소프트웨어) ----------

def software(params=None) -> dict:
  """the updater's state as 설정 > 소프트웨어 shows it, and what its button does now"""
  params = params or get_params()
  state = param_str(params, "UpdaterState") or "idle"
  ready = param_bool(params, "UpdateAvailable")
  fetch = param_bool(params, "UpdaterFetchAvailable")
  failed = (param_str(params, "UpdateFailedCount") or "0").strip() not in ("", "0")
  parts = param_str(params, "UpdaterCurrentDescription").split(" / ")
  if state != "idle":
    step, label, message = "", "진행 중", state
  elif ready:
    step, label, message = "install", "설치 (재부팅)", "새 버전을 받았습니다: " + param_str(params, "UpdaterNewDescription")
  elif fetch:
    step, label, message = "download", "받기", "새 버전이 있습니다."
  else:
    step, label = "check", "업데이트 확인"
    message = "업데이트 확인 실패" if failed else ("마지막 확인 " + param_str(params, "LastUpdateTime")[:16].replace("T", " ")
                                                if param_str(params, "LastUpdateTime") else "아직 확인 안 함")
  return {"branch": param_str(params, "GitBranch") or param_str(params, "UpdaterTargetBranch"),
          "commit": (param_str(params, "GitCommit") or (parts[2] if len(parts) >= 4 else ""))[:7],
          "version": parts[0] if len(parts) >= 4 else " / ".join(parts),
          "date": parts[3] if len(parts) >= 4 else "",
          "state": state, "message": message, "step": step, "button": label,
          "map_key": bool(param_str(params, "MapboxToken").strip())}  # only whether one is saved, never the key


MAP_KEY = re.compile(r"pk\.[A-Za-z0-9._-]{20,400}")


def set_map_key(key, params=None) -> tuple[int, str]:
  """the Mapbox key of the K-model Nav's map (MapboxToken, as 설정 > 소프트웨어 > 지도 키), pasted in the browser:
  the phone's own screen can't paste. mapsd reads it again within a second"""
  params = params or get_params()
  key = key.strip() if isinstance(key, str) else ""
  if not MAP_KEY.fullmatch(key):
    return 400, "Mapbox 키는 pk. 로 시작합니다. 키 전체를 붙여넣으세요."
  params.put("MapboxToken", key)
  return 200, "지도 키를 저장했습니다."


def signal_updater(sig: str) -> None:
  subprocess.run(["pkill", "-" + sig, "-f", "system.updated.updated"], timeout=5, check=False)


def update(state: "State", params=None) -> tuple[int, str]:
  """설정 > 소프트웨어's button: check, then download a new version, then install it by rebooting; as on the S20 only
  engaged stops it (moving too: the S20's INSTALL reboots while driving when not engaged)"""
  params = params or get_params()
  s = software(params)
  if state.get()["engaged"]:
    return 409, "업데이트는 인게이지를 해제한 상태에서만 됩니다."
  if s["step"] == "install":
    params.put_bool("DoReboot", True)
    return 200, "재부팅하며 새 버전을 설치합니다."
  if s["step"] == "download":
    signal_updater("SIGUSR2")
    return 200, "새 버전을 받는 중입니다..."
  if s["step"] == "check":
    signal_updater("SIGUSR1")
    return 200, "업데이트 확인 중..."
  return 409, "업데이트가 진행 중입니다: " + s["state"]


def system_action(what: str, state: "State", params=None) -> tuple[int, str]:
  if what not in SYSTEM_ACTIONS:
    return 400, "잘못된 요청입니다."
  reason = state.block_reason()
  if reason:
    return 409, reason
  params = params or get_params()
  if what == "restart":
    if not state.get()["started"]:
      return 409, "시동이 꺼져 있습니다. 주행 프로세스는 시동을 켜면 시작됩니다."
    params.put_bool("OnroadCycleRequested", True)
  elif what == "rebuild":  # as 설정 > 장치 > 재빌드
    def run():
      subprocess.run(f"cd {BASE}; scons -c; rm .sconsign.dblite; rm -rf /tmp/scons_cache; rm prebuilt", shell=True,
                     check=False)
      params.put_bool("DoReboot", True)
    threading.Thread(target=run, daemon=True).start()
  else:
    params.put_bool("DoReboot", True)
  return 200, SYSTEM_ACTIONS[what]


# ---------- Bluetooth remote (설정 > NOO > 블루투스 리모컨) ----------

def remote_snapshot(params=None) -> dict:
  from s20.glb.bt_remote import mappings
  params = params or get_params()
  actions, gestures = catalog.remote_names()
  return {"enabled": param_str(params, "BtRemoteEnabled").strip() not in ("", "0", "False"),
          "device": param_str(params, "BtRemoteDevice").strip(), "status": param_str(params, "BtRemoteStatus").strip(),
          "learning": bool(param_str(params, "BtRemoteLearn").strip()),
          "mapping": mappings(param_str(params, "BtRemoteMapping")), "actions": actions, "gestures": gestures}


def remote_change(payload: dict, state: State, params=None) -> tuple[int, str]:
  from s20.glb.bt_remote import TOKEN, mappings
  params = params or get_params()
  actions, gestures = catalog.remote_names()
  action_ids = [a for a, _ in actions]
  op = payload.get("op")
  if op == "learn_cancel":
    params.remove("BtRemoteLearn")
    return 200, "학습을 취소했습니다."
  if not state.get()["parked"]:
    return 409, "P단에 세운 뒤 (또는 시동 끈 상태에서) 하세요."
  if op == "learn":
    action, gesture = payload.get("action"), payload.get("gesture")
    if action not in action_ids or gesture not in [g for g, _ in gestures]:
      return 400, "기능과 누르는 방법을 고르세요."
    params.remove("BtRemoteStatus")
    params.put("BtRemoteLearn", f"{action}|{gesture}|{uuid.uuid4().hex}")
    return 200, "45초 안에 리모컨 버튼을 누르세요."
  if op == "clear":
    for k in ("BtRemoteLearn", "BtRemoteDevice", "BtRemoteMapping"):
      params.remove(k)
    return 200, "리모컨과 배운 버튼을 모두 지웠습니다."
  if op != "set":
    return 400, "잘못된 요청입니다."
  slot, action = payload.get("slot"), payload.get("action")
  if not isinstance(slot, str) or not TOKEN.fullmatch(slot) or action not in ("", *action_ids):
    return 400, "버튼과 기능을 확인하세요."
  mapping = mappings(param_str(params, "BtRemoteMapping"))
  if param_str(params, "BtRemoteLearn").strip() or mapping.get(slot, "") != payload.get("previous", ""):
    return 409, "리모컨 설정이 바뀌었거나 학습 중입니다. 새로고침하세요."
  if action:
    if slot not in mapping and len(mapping) >= 96:
      return 400, "더 배정할 수 없습니다."
    mapping[slot] = action
  else:
    mapping.pop(slot, None)
  params.put("BtRemoteMapping", json.dumps(mapping, separators=(",", ":")))
  return 200, "저장했습니다."


# ---------- HTTP ----------

class Server(ThreadingHTTPServer):
  daemon_threads = True
  allow_reuse_address = True

  def __init__(self, address, secret: str, state: State | None = None, settings: Settings | None = None, params=None):
    super().__init__(address, Handler)
    self.authorization = b"Basic " + base64.b64encode(f"{USER}:{secret}".encode())
    self.params = params
    self.state = state or State()
    self.settings = settings or Settings(self.state, params)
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
      return self.send_json(software(srv.params))
    if path == "/api/remote.json":
      return self.send_json(remote_snapshot(srv.params))
    if path == "/api/shell.json":
      return self.send_json({"checks": shell.CHECKS, "allowed": shell.allowed(srv.params)})
    if path == "/api/check.json":
      status, text = shell.check(query.get("name", [""])[0], srv.params, software(srv.params))
      return self.send_json({"output": text}, status)
    if path == "/api/tmux.json":
      try:
        r = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", "comma", "-S", "-400"], capture_output=True,
                           text=True, timeout=5, errors="replace")
        out = r.stdout.rstrip() if r.returncode == 0 else ""
      except (OSError, subprocess.TimeoutExpired):
        out = ""
      if not out:
        launch = read_text("/tmp/launch_log", 65536).rstrip()
        out = ("tmux 세션 comma 가 없습니다 (openpilot 이 tmux 없이 실행 중)."
               + ("\n\n--- 시작 기록 (/tmp/launch_log) ---\n" + launch if launch else ""))
      return self.send_json({"output": out})
    if path == "/api/logs.json":
      return self.send_json(routes(srv.state.get()["started"]))
    if path == "/api/summary.json":
      return self.drive_summary(query)
    if path == "/api/files.json":
      return self.send_json({"screen": list_files()})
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
    m = re.fullmatch(r"/files/(screen)/([^/]+)", path)
    if m:
      p = file_path(m.group(1), m.group(2))
      try:
        if p is None:
          raise FileNotFoundError
        f = open(p, "rb")
      except OSError:
        return self.send_error(404)
      with f:
        return self.send_file(f, "video/mp4", m.group(2) if "save" in query else None)
    self.send_error(404)

  def drive_summary(self, query: dict) -> None:
    """GET /api/summary.json[?route=<route> | ?day=YYYY-MM-DD][&log=rlog]: s20/web/summary.py, for an AI agent"""
    route = (query.get("route") or [""])[0]
    day = (query.get("day") or [""])[0]
    if route and not re.fullmatch(r"[\w-]{1,64}", route) or day and not summary.DAY.fullmatch(day):
      return self.send_json({"output": "route 또는 day 가 잘못됐습니다."}, 400)
    prefer = "rlog" if (query.get("log") or [""])[0] == "rlog" else "qlog"
    selected = summary.pick_routes(routes(self.server.state.get()["started"], limit=200), route or None, day or None)
    if not selected:
      return self.send_json({"output": "그 주행 로그가 없습니다."}, 404)
    try:
      # the request's own thread, lowest priority: reading a day's logs takes seconds of CPU
      os.setpriority(os.PRIO_PROCESS, 0, HEAVY_NICE)
    except (AttributeError, OSError):
      pass
    with SUMMARY_LOCK:
      data = summary.summarize(selected, log_root(), read_log, prefer)
    data["settings"] = summary.settings_snapshot(self.server.settings.rows(), self.server.params)
    self.send_json(data)

  def replay(self, segment: str) -> None:
    if not SEGMENT.fullmatch(segment):
      return self.send_error(404)
    for name in LOG_FILES:
      try:
        f = open_log(segment, name)
      except OSError:
        continue
      try:
        # the request's own thread, lowest priority: decompressing and reading up to 64 MB of log takes seconds of CPU
        os.setpriority(os.PRIO_PROCESS, 0, HEAVY_NICE)
      except (AttributeError, OSError):
        pass
      try:
        with f:
          data = replay_data(read_log(f))
      except Exception as e:  # noqa: BLE001  any log this cannot read: a message, not a dropped request
        return self.send_json({"output": f"이 구간을 읽지 못했습니다: {e}"}, 503)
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
    if action == "voice":  # the GC web app's microphone (s20/web/voice.py)
      texts, last = p.get("texts"), p.get("list")
      if not isinstance(texts, list) or (last is not None and not isinstance(last, list)):
        return 400, "잘못된 요청입니다."
      return 200, voice.handle(srv.settings, [t[:200] for t in texts if isinstance(t, str)], last)
    if action == "update":
      return update(state, srv.params)
    if action == "shell":
      return shell.run(p.get("command"), state, srv.params)
    if action == "map-key":
      return set_map_key(p.get("key"), srv.params)
    if action == "system":
      return system_action(p.get("action"), state, srv.params)
    if action == "remote":
      return remote_change(p, state, srv.params)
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


def run_in_background() -> None:
  """the calling thread (Linux: affinity and nice are per thread; threads started later inherit them)"""
  try:
    os.sched_setaffinity(0, BACKGROUND_CORES & os.sched_getaffinity(0) or os.sched_getaffinity(0))
  except (AttributeError, OSError):
    pass
  try:
    os.setpriority(os.PRIO_PROCESS, 0, max(os.getpriority(os.PRIO_PROCESS, 0), BACKGROUND_NICE))
  except (AttributeError, OSError):
    pass


def main():
  run_in_background()  # before the server's threads: they inherit it
  while True:  # the manager does not start a dead process again: keep trying (port still taken after a restart, ...)
    try:
      params = get_params()
      with Server(("0.0.0.0", PORT), password(params), params=params) as srv:
        print(f"gcweb: http://<phone>:{PORT}")
        srv.serve_forever()
    except Exception:
      traceback.print_exc()
      time.sleep(5)


if __name__ == "__main__":
  main()
