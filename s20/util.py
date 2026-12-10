"""
Small helpers the GC pilot daemons share.
"""
import json
import os


def android_argv(*args: str) -> list[str]:
  """a command run as root in Android (the phone ROM's rootfs is a chroot in it)"""
  argv = ["chroot", "/proc/1/root", *args]
  return argv if os.geteuid() == 0 else ["sudo", "-n"] + argv


def write_atomic(path: str, data) -> bool:
  """write str / bytes to path through path.tmp, so a reader never sees half a file. False on an OS error"""
  try:
    with open(path + ".tmp", "wb" if isinstance(data, bytes) else "w") as f:
      f.write(data)
    os.replace(path + ".tmp", path)
    return True
  except OSError:
    return False


def write_json(path: str, obj, **dump_kw) -> bool:
  """write_atomic of json.dumps(obj, **dump_kw)"""
  try:
    text = json.dumps(obj, **dump_kw)
  except (TypeError, ValueError):
    return False
  return write_atomic(path, text)
