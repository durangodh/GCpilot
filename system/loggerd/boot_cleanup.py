"""The recording marks (*.lock) a power cut left behind are taken away once after each start of the device.

loggerd and encoderd put one beside every file they write and take it away when the file is done. With one left the
deleter keeps that segment for good, and with the storage full newer drives go instead."""
import os
import re
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware.hw import Paths

SEGMENT = re.compile(r".+--[0-9]+")
MARKER = ".recording_locks_cleared"  # in the shared memory: gone after a restart of the device, not of the manager


def clear_recording_locks(root: str | None = None, shm: str | None = None) -> int:
  """how many were taken away. Before anything records; a manager started anew leaves them, somebody may still write"""
  root, shm = root or Paths.log_root(), shm or Paths.shm_path()
  cleared = 0
  try:
    (Path(shm) / MARKER).touch(exist_ok=False)
    with os.scandir(root) as segments:
      for segment in segments:
        if not SEGMENT.fullmatch(segment.name) or not segment.is_dir(follow_symlinks=False):
          continue
        try:
          with os.scandir(segment.path) as files:
            for file in files:
              if file.name.endswith(".lock") and file.is_file(follow_symlinks=False):
                os.unlink(file.path)
                cleared += 1
        except OSError:
          cloudlog.exception(f"recording marks of {segment.name}")
  except (FileExistsError, FileNotFoundError):  # done already since the start; no recordings yet
    pass
  except OSError:
    cloudlog.exception("recording marks")
  if cleared:
    cloudlog.warning(f"{cleared} recording marks left by a power cut taken away")
  return cleared
