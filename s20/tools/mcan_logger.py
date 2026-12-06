#!/usr/bin/env python3
"""Raw CAN frames of panda bus 1 (the Genesis DH M-CAN tap) to a file, in candump -l format (SavvyCAN and python-can
read it):
  (1700000000.123456) can1 4F1#0102030405060708
Frames the panda sent itself come back from pandad as src bus+128 (sent) or bus+192 (rejected by the safety); they
are kept too (can129 / can193 for bus 1), so our own stock-HUD frames sit next to the AVN's.

Two ways to run it (g_blinker's selfdrive/debug/mcan_logger.py, for the S20):
  - the S20McanLog setting (settings app, M-CAN): manager runs main() while onroad, one file per drive;
  - by hand over SSH while openpilot runs: python3 -m s20.tools.mcan_logger [--bus 1 2]
    Enter drops a numbered mark (e.g. "turn icon changed") into *_marks.log, Ctrl+C stops.
Files: /root/mcan_logs in the chroot (SFTP, like the screen recordings); a new file after FILE_MAX_MB, the oldest
deleted when all of them pass TOTAL_MAX_MB.
"""
import argparse
import os
import sys
import threading
import time

LOG_DIR = os.environ.get("S20_MCAN_LOG_DIR", "/root/mcan_logs")
FILE_MAX_MB = 50
TOTAL_MAX_MB = 300
SENT, REJECTED = 128, 192  # pandad's src offsets for the panda's own frames


def sources(buses) -> set:
  """the pandad src values to keep for these buses: received, sent by us, rejected by the safety"""
  return {b + off for b in buses for off in (0, SENT, REJECTED)}


def frame_line(t: float, src: int, address: int, dat: bytes) -> str:
  return f"({t:.6f}) can{src} {address:03X}#{bytes(dat).hex().upper()}\n"


def prune(d: str, max_bytes: int, keep: str = "") -> list:
  """deletes the oldest mcan_*.log (with its marks) until the rest fit in max_bytes; never `keep` (being written)"""
  try:
    names = sorted(n for n in os.listdir(d) if n.startswith("mcan_") and n.endswith(".log"))
  except OSError:
    return []
  sizes = {}
  for n in names:
    try:
      sizes[n] = os.path.getsize(os.path.join(d, n))
    except OSError:
      sizes[n] = 0
  total, gone = sum(sizes.values()), []
  for n in names:  # oldest first (the name is the start time)
    if total <= max_bytes:
      break
    if n == os.path.basename(keep):
      continue
    try:
      os.remove(os.path.join(d, n))
    except OSError:
      continue
    total -= sizes[n]
    gone.append(n)
  return gone


def new_name(d: str) -> str:
  return os.path.join(d, time.strftime("mcan_%Y%m%d_%H%M%S") + ".log")


def mark_reader(marks_f):
  n = 0
  for line in sys.stdin:
    n += 1
    label = line.strip().encode("utf-8", "replace").decode("utf-8", "replace")
    try:
      marks_f.write(f"{time.time():.6f} MARK {n} {label}\n")  # noqa: TID251  wall clock, as the frames
      marks_f.flush()
    except Exception as e:  # a label never stops the marks, the time is what matters
      print(f"mark {n} write failed: {e}")
      continue
    print(f"mark {n}")


def record(buses=(1,), d: str = LOG_DIR, marks: bool = False, verbose: bool = False) -> None:
  from openpilot.cereal import messaging
  os.makedirs(d, exist_ok=True)
  keep = sources(buses)
  sock = messaging.sub_sock("can", conflate=False, timeout=1000)
  path = new_name(d)
  prune(d, TOTAL_MAX_MB << 20)
  log_f = open(path, "w")
  marks_f = None
  if marks:
    marks_f = open(path[:-4] + "_marks.log", "w", encoding="utf-8", errors="replace")
    threading.Thread(target=mark_reader, args=(marks_f,), daemon=True).start()
  if verbose:
    print(f"recording bus {sorted(buses)} (own sent +{SENT}, rejected +{REJECTED}) to {path}")
    print("Enter = mark, Ctrl+C = stop" if marks else "Ctrl+C = stop")
  wall0 = mono0 = None  # logMonoTime -> wall clock, so marks and videos line up with the frames
  count, ids, last = 0, set(), time.monotonic()
  try:
    while True:
      for evt in messaging.drain_sock(sock, wait_for_one=True):
        if wall0 is None:
          wall0, mono0 = time.time(), evt.logMonoTime  # noqa: TID251
        t = wall0 + (evt.logMonoTime - mono0) * 1e-9
        for c in evt.can:
          if c.src in keep:
            log_f.write(frame_line(t, c.src, c.address, c.dat))
            count += 1
            ids.add((c.src, c.address))
      now = time.monotonic()
      if now - last > 5.:
        last = now
        log_f.flush()
        if verbose:
          print(f"{count} frames, {len(ids)} ids")
        if log_f.tell() > FILE_MAX_MB << 20:
          log_f.close()
          path = new_name(d)
          log_f = open(path, "w")
          prune(d, TOTAL_MAX_MB << 20, keep=path)
  except KeyboardInterrupt:
    pass
  finally:
    log_f.close()
    if marks_f is not None:
      marks_f.close()
  if verbose:
    print(f"\nsaved {count} frames ({len(ids)} ids), last file {path}")


def main():
  """manager (S20McanLog, onroad): bus 1, no marks"""
  record((1,))


def cli():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--bus", type=int, nargs="+", default=[1], help="panda buses to record (default 1)")
  parser.add_argument("--dir", default=LOG_DIR, help=f"output directory (default {LOG_DIR})")
  args = parser.parse_args()
  record(tuple(args.bus), args.dir, marks=sys.stdin.isatty(), verbose=True)


if __name__ == "__main__":
  cli()
