#!/usr/bin/env python3
"""Runs on the Jetson beside Jetlink (install_parallax.sh): works out Parallax for the phone (selfdrive/modeld/parallax/jetson.py).
It takes the big model's features back from the phone, as Jetlink gives them to the phone only. Nothing of Jetlink is changed."""
import socket
import sys
import threading
import time
import traceback
from types import ModuleType

try:
  import openpilot.common.transformations.orientation  # noqa: F401
except ImportError:
  # comma's files name these of openpilot for cutting the camera's pictures, which the phone does
  for name in ('openpilot.common', 'openpilot.common.transformations', 'openpilot.common.transformations.camera',
               'openpilot.common.transformations.orientation'):
    sys.modules[name] = ModuleType(name)
  sys.modules['openpilot.common.transformations.camera'].view_frame_from_device_frame = None
  sys.modules['openpilot.common.transformations.orientation'].rot_from_euler = None

from openpilot.selfdrive.modeld.parallax.network import ParallaxDrive
from openpilot.selfdrive.modeld.parallax.wire import HELLO, PORT, pack_answer, read, read_request


def failed(what):
  traceback.print_exc()


def serve(sock, address):
  try:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    # a phone that went away without a word
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in ((socket.TCP_KEEPIDLE, 10), (socket.TCP_KEEPINTVL, 5), (socket.TCP_KEEPCNT, 3)):
      sock.setsockopt(socket.IPPROTO_TCP, option, value)
    sock.settimeout(5.)
    hello = read(sock, len(HELLO))
    drive = ParallaxDrive(failed)
    drive.load()  # before the phone sends frames, whose answers would be late
    sock.sendall(HELLO)
    if hello != HELLO:
      print('a phone with another version:', address[0], flush=True)
      return
    sock.settimeout(None)
    print('phone connected:', address[0], flush=True)
    row, frames, busy, slowest = None, 0, 0., 0.
    while True:
      frame, audio = read_request(sock, row)
      started = time.perf_counter()
      row = frame.row
      forecast = drive.update(frame, audio)
      took = time.perf_counter() - started
      sock.sendall(pack_answer(frame.frame_id, forecast, took))
      drive.ahead()
      frames, busy, slowest = frames + 1, busy + took, max(slowest, took)
      if frames == 1200:
        print(f'{busy / frames * 1e3:.1f} ms a frame, {slowest * 1e3:.1f} ms at most', flush=True)
        frames, busy, slowest = 0, 0., 0.
  except OSError as e:
    print('phone gone:', e, flush=True)
  except Exception:
    traceback.print_exc()
  finally:
    sock.close()


def main():
  port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
  ParallaxDrive().load()  # its files, before the first frame
  server = socket.create_server(('', port))
  print('ready on port', port, flush=True)
  while True:
    threading.Thread(target=serve, args=server.accept(), daemon=True).start()


if __name__ == '__main__':
  main()
