#!/usr/bin/env python3
"""Runs on the Jetson beside Jetlink and Parallax (s20/jetson/install_parallax.sh): looks for traffic lights in the phone's road picture
(selfdrive/modeld/signal_light/observer.py). It answers each picture and asks for none: how often one comes is the phone's choice.
It yields to everything else there, and nothing waits for it."""
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / 'cv')]  # the service's own OpenCV: the system's packages stay as they are
for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS'):
  os.environ[name] = '1'

import cv2
import numpy as np

import wire
from tracker import LIBRARY, Tracker

REPORT = 600  # pictures


def to_rgb(data):
  """the picture's upper rows as they came, black below"""
  w, rows = wire.WIDTH, wire.ROWS
  raw = np.frombuffer(data, np.uint8)
  rgb = np.zeros((wire.HEIGHT, w, 3), np.uint8)
  cv2.cvtColorTwoPlane(raw[:w * rows].reshape(rows, w), raw[w * rows:].reshape(rows // 2, w // 2, 2), cv2.COLOR_YUV2RGB_NV12, dst=rgb[:rows])
  return rgb


def serve(sock, address, library=LIBRARY):
  try:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    # a phone that went away without a word
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in ((socket.TCP_KEEPIDLE, 10), (socket.TCP_KEEPINTVL, 5), (socket.TCP_KEEPCNT, 3)):
      sock.setsockopt(socket.IPPROTO_TCP, option, value)
    sock.settimeout(5.)
    hello = wire.read(sock, len(wire.HELLO))
    sock.sendall(wire.HELLO)
    if hello != wire.HELLO:
      print('a phone with another version:', address[0], flush=True)
      return
    sock.settimeout(None)
    print('phone connected:', address[0], flush=True)
    tracker, pictures, busy, slowest = None, 0, 0., 0.
    while True:
      what, frame_id, seconds = wire.REQUEST.unpack(wire.read(sock, wire.REQUEST.size))
      data = wire.read(sock, wire.PICTURE)
      started, cpu = time.perf_counter(), time.thread_time()
      if what & wire.NEW or tracker is None:
        tracker = Tracker(library)
      result = tracker.process(to_rgb(data), seconds, bool(what & wire.STOPPED))
      sock.sendall(wire.pack_answer(frame_id, time.thread_time() - cpu, result))
      took = time.perf_counter() - started
      pictures, busy, slowest = pictures + 1, busy + took, max(slowest, took)
      if pictures == REPORT:
        print(f'{busy / pictures * 1e3:.1f} ms a picture, {slowest * 1e3:.1f} ms at most', flush=True)
        pictures, busy, slowest = 0, 0., 0.
  except OSError as e:
    print('phone gone:', e, flush=True)
  except Exception:
    traceback.print_exc()
  finally:
    sock.close()


def main():
  port = int(sys.argv[1]) if len(sys.argv) > 1 else wire.PORT
  library = Path(sys.argv[2]) if len(sys.argv) > 2 else LIBRARY
  cv2.setNumThreads(1)
  Tracker(library).process(to_rgb(bytes(wire.PICTURE)), 0.)  # all of it works, before the port is there
  server = socket.create_server(('', port))
  print('ready on port', port, flush=True)
  while True:
    threading.Thread(target=serve, args=(*server.accept(), library), daemon=True).start()


if __name__ == '__main__':
  main()
