"""GC web's 터미널: checks that only read (a button each), and commands typed in the browser as over SSH.

Typed commands run only when the phone's own screen allows them (설정 > 네트워크 > GC 웹 명령어 입력, GcWebShell: off until
switched on there, GC web cannot switch it on), and with the car stopped and openpilot not engaged. One at a time, no
keyboard input, stopped after TIMEOUT or once the car moves."""
import glob
import os
import re
import selectors
import shutil
import signal
import subprocess
import threading
import time

SHELL_KEY = "GcWebShell"
BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TIMEOUT = 30.  # s
MAX_COMMAND = 2000  # letters
MAX_OUTPUT = 200_000  # bytes; the command is stopped there
USB_DEVICES = "/sys/bus/usb/devices"
PANDA_VIDS = ("bbaa", "3801")
PANDA_PIDS = {"ddcc": "판다가 보입니다 (정상 펌웨어)", "ddee": "판다가 보입니다 (펌웨어를 넣는 중이거나 부트로더 상태)"}
DFU = ("0483", "df11")
CHECKS = [("panda", "판다 확인"), ("car", "고른 차종"), ("version", "지금 버전"), ("disk", "저장 공간")]
ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])|[\x00-\x08\x0b-\x1f\x7f]")
SECRETS = re.compile(r"(?<=://)[^\s/@]+(?=@)|\b(?:gh[a-z]_|github_pat_)\w{16,}|\b[ps]k\.[A-Za-z0-9_-]{16,}[A-Za-z0-9._-]*")
SECRET_KEYS = ("GcWebPassword", "MapboxToken", "AccessToken", "AssistNowToken", "SecOCKey")
RUNNING = threading.Lock()


# ---------- checks ----------

def usb_ids() -> list[tuple[str, str]] | None:
  """(vendor, product) of every USB device, listed as pandad does (libusb; nothing is opened), else from the kernel's
  own list; None: neither works"""
  try:
    import usb1
    with usb1.USBContext() as context:
      return [(f"{d.getVendorID():04x}", f"{d.getProductID():04x}") for d in context.getDeviceList(skip_on_error=True)]
  except Exception:
    return kernel_usb_ids()


def kernel_usb_ids(folder: str = USB_DEVICES) -> list[tuple[str, str]] | None:
  if not os.path.isdir(folder):
    return None
  ids = []
  for path in sorted(glob.glob(os.path.join(folder, "*", "idVendor"))):
    try:
      with open(path) as v, open(os.path.join(os.path.dirname(path), "idProduct")) as p:
        ids.append((v.read().strip().lower(), p.read().strip().lower()))
    except OSError:
      pass  # unplugged meanwhile
  return ids


def panda_text(ids: list[tuple[str, str]] | None) -> str:
  if ids is None:
    return "이 폰에서는 USB 목록을 볼 수 없어 확인할 수 없습니다."
  found = [PANDA_PIDS[p] for v, p in ids if v in PANDA_VIDS and p in PANDA_PIDS]
  if DFU in ids:
    found.append("복구 모드(DFU)인 판다가 보입니다")
  text = "\n".join(found) or "판다가 안 보입니다. 케이블·젠더, 하네스 커넥터, 차 전원을 확인하세요."
  return text + "\n\nUSB 목록: " + (", ".join(f"{v}:{p}" for v, p in ids) or "없음")


def check(name, params, software: dict) -> tuple[int, str]:
  if name == "panda":
    return 200, panda_text(usb_ids())
  if name == "car":
    car = params.get("SelectedCar_v2")
    car = car.decode("utf-8", "replace") if isinstance(car, bytes) else str(car or "")
    return 200, "고른 차종: " + (car.strip() or "없음 (자동 인식)")
  if name == "version":
    return 200, "\n".join(f"{k}: {software[v] or '-'}" for k, v in (("브랜치", "branch"), ("커밋", "commit"), ("날짜", "date")))
  if name == "disk":
    d = shutil.disk_usage("/data" if os.path.isdir("/data") else BASE)
    return 200, f"남은 공간 {d.free / 1e9:.1f} GB / 전체 {d.total / 1e9:.1f} GB"
  return 400, "잘못된 요청입니다."


# ---------- typed commands ----------

def allowed(params) -> bool:
  try:
    return bool(params.get_bool(SHELL_KEY))
  except Exception:
    return False


def block_reason(state, params) -> str | None:
  if not allowed(params):
    return "폰의 설정 > 네트워크에서 'GC 웹 명령어 입력'을 켜세요."
  if not state.get()["known"]:
    return "차 상태를 아직 모릅니다. 잠시 뒤 다시 하세요."
  return state.block_reason()


def clean(raw: bytes, params=None) -> str:
  """what the page shows (and copies, to send to someone): no terminal codes, no tokens, keys or passwords"""
  text = ESCAPES.sub("", raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n"))
  for key in SECRET_KEYS if params is not None else ():
    try:
      value = params.get(key)
    except Exception:
      continue
    value = (value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value or "")).strip()
    if len(value) >= 6:
      text = text.replace(value, "***")
  return SECRETS.sub("***", text).rstrip()


def run(command, state, params, timeout: float = TIMEOUT) -> tuple[int, str]:
  if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND or "\0" in command:
    return 400, "명령어를 확인하세요."
  reason = block_reason(state, params)
  if reason:
    return 409, reason
  if not RUNNING.acquire(blocking=False):
    return 409, "앞의 명령어가 아직 실행 중입니다."
  try:
    return 200, _run(command.replace("\r\n", "\n"), state, params, timeout)
  finally:
    RUNNING.release()


def _run(command: str, state, params, timeout: float) -> str:
  proc = subprocess.Popen(["bash", "-c", command], cwd=BASE, env=dict(os.environ, TERM="dumb", PAGER="cat", GIT_PAGER="cat"),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
  out, note, end, eof = bytearray(), "", time.monotonic() + timeout, False
  try:
    with selectors.DefaultSelector() as sel:
      sel.register(proc.stdout, selectors.EVENT_READ)
      while not note:
        if eof:
          time.sleep(0.1)
        elif sel.select(0.1):
          chunk = os.read(proc.stdout.fileno(), 65536)
          out += chunk
          eof = not chunk
          if eof:
            sel.unregister(proc.stdout)
          elif len(out) <= MAX_OUTPUT and time.monotonic() < end:
            continue  # more may be waiting
        if proc.poll() is not None:
          while not eof and len(out) <= MAX_OUTPUT and sel.select(0):  # its last words; something it left behind
            chunk = os.read(proc.stdout.fileno(), 65536)              # may still hold the pipe
            out += chunk
            eof = not chunk
          break
        if len(out) > MAX_OUTPUT:
          note = "결과가 너무 길어 멈췄습니다."
        elif time.monotonic() > end:
          note = f"{timeout:g}초가 지나 멈췄습니다."
        else:
          reason = block_reason(state, params)
          note = "멈췄습니다: " + reason if reason else ""
  finally:
    try:
      os.killpg(proc.pid, signal.SIGKILL)  # with everything it started
    except (ProcessLookupError, PermissionError):
      pass
    proc.wait()
    proc.stdout.close()
  if not note and proc.returncode:
    note = f"오류로 끝났습니다 (코드 {proc.returncode})."
  text = clean(bytes(out[:MAX_OUTPUT]), params)
  return "\n".join(filter(None, [text, f"[{note}]" if note else ""])) or "(결과 없음)"
