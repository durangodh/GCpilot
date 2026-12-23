#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of jetlink and is licensed under the MIT License.
See the LICENSE file in the root directory for more details.

Inference server entrypoint: a Jetson in the car.

    python3 -m jetlink.server.main --transport tcp --port 5599

    # build an engine ahead of time, no client needed
    python3 -m jetlink.server.main --build /path/to/big_driving_supercombo.onnx
"""
from __future__ import annotations

import _thread
import argparse
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from jetlink.server import platform
from jetlink.server.backends import NAMES, select
from jetlink.server.cache import EngineCache
from jetlink.server.session import EngineHost, Session
from jetlink.server.telemetry import pick_source
from jetlink.transport.base import LinkError

log = logging.getLogger('jetlink.server')

# Longer than the client's FRAME_TIMEOUT, so it is the one that gives up.
DRAIN_TIMEOUT = 5.0


def _serve(cache: EngineCache, open_transport, host: EngineHost | None = None) -> None:
  """Serve one client at a time forever.

  `open_transport()` returns a transport, or None to wait and retry. The engine
  host is shared across sessions: the client reconnects at every drive and the
  engine must not reload.

  `host` comes from main(), which closes it; on its own this loop makes and closes its own.
  """
  owns_host = host is None
  if host is None:
    host = EngineHost(cache, pick_source(cache.backend.name))
  # before accepting anything, so two callers cannot race to start GPU loads
  host.preload()
  waiting_detail = getattr(open_transport, 'waiting_detail', 'waiting for a client')
  link = ''
  try:
    while True:
      transport = open_transport()
      if transport is None:
        if link != 'waiting':
          link = 'waiting'
          host.emit('link', {'state': 'waiting', 'detail': waiting_detail, 'peer': None})
        time.sleep(2.0)
        continue
      link = 'connected'
      host.emit('link', {'state': 'connected', 'detail': '', 'peer': getattr(transport, 'peer', None)})
      session = Session(transport, host)
      detail = ''
      try:
        session.serve_forever()
      except LinkError as e:
        detail = str(e)
        log.info("session ended: %s", e)
      finally:
        session.close()
        if getattr(transport, '_desynced', False):
          # The client is still mid-message. Let it finish and time out rather
          # than reopening under it; see StreamTransport.drain.
          transport.drain(DRAIN_TIMEOUT)
        transport.close()
        link = 'disconnected'
        host.emit('link', {'state': 'disconnected', 'detail': detail, 'peer': None})
        log.info("client disconnected")
  finally:
    if owns_host:
      # Ctrl-C or a stop: release the engine on the thread that owns it rather
      # than leaving it to interpreter teardown, which some runtimes survive
      # less well than others (backends/tinygrad/owner.py). With a host from
      # main(), main() is what closes it.
      host.close()


def _watch_parent(pid: int, interval: float = 1.0) -> None:
  """Stop when the process that launched us is gone.

  The Mac app owns this process; orphaned, it would keep the GPU, the engine
  and the gadget for as long as the machine was up. getppid changing is the
  portable signal, and a SIGINT puts the shutdown where every other stop
  already lands, so there is one way down and it is the tested one.
  """
  while True:
    time.sleep(interval)
    if os.getppid() != pid:
      log.warning("parent process gone, shutting down")
      _interrupt_main()
      return


def _interrupt_main() -> None:
  """Ctrl-C from a thread that is not the main one; see control.interrupt_main."""
  try:
    if sys.platform == 'win32':
      raise OSError('no process-directed SIGINT on Windows')
    os.kill(os.getpid(), signal.SIGINT)
  except (AttributeError, OSError, ValueError):
    _thread.interrupt_main()


def _tcp_opener(args):
  from jetlink.transport.tcp import TcpTransport
  srv = TcpTransport.listen(args.host, args.port)
  log.info("listening on %s:%d", args.host, args.port)

  def open_transport():
    transport, addr = TcpTransport.accept(srv)
    log.info("client connected from %s", addr)
    # Who is on the other end, for the control channel's link event.
    transport.peer = f"{addr[0]}:{addr[1]}"
    return transport
  open_transport.waiting_detail = f"listening on {args.host}:{args.port}"
  return open_transport


OPENERS = {'tcp': _tcp_opener}


def main(argv=None) -> int:
  p = argparse.ArgumentParser(description='jetlink inference server')
  p.add_argument('--backend', choices=NAMES, default='trt')
  p.add_argument('--device', default='auto', help='a CUDA device index')
  p.add_argument('--transport', choices=tuple(OPENERS), default='tcp')
  p.add_argument('--host', default='0.0.0.0')
  p.add_argument('--port', type=int, default=5599)
  p.add_argument('--cache', default=str(platform.default_cache_dir()),
                 help='engines and uploaded models; JETLINK_CACHE sets the default')
  p.add_argument('--parent-pid', type=int, default=None, metavar='PID',
                 help='exit cleanly once this process is no longer our parent, and lead a '
                      'process group of our own so that parent can reap the workers')
  p.add_argument('--build', metavar='ONNX', help='build an engine and exit')
  p.add_argument('--dump-spec', metavar='ONNX',
                 help='write this model\'s spec as json to stdout and exit')
  p.add_argument('--log-level', default='INFO')
  args = p.parse_args(argv)

  logging.basicConfig(
    level=getattr(logging, args.log_level.upper(), logging.INFO),
    format='%(asctime)s %(levelname)-7s %(name)s: %(message)s')

  try:
    # A stop from launchd, docker or the app arrives as SIGTERM; the clean
    # shutdown already written is the one Ctrl-C takes. SIGINT is set as well
    # rather than inherited: a shell that starts this in the background with &
    # hands the child SIG_IGN, and then nothing (the control channel's shutdown
    # included) can stop it short of SIGTERM.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
  except (ValueError, OSError, AttributeError):
    pass  # not the main thread, or a platform without these signals

  if args.parent_pid:
    # Lead a process group of our own, so the app can take the ORT worker down
    # with one killpg when we die by a signal instead of leaving it orphaned
    # with the engine half built. Not done for a terminal: the shell's job
    # control (Ctrl-C reaching the group) is what keeps a bare run stoppable.
    if hasattr(os, 'setpgrp'):
      try:
        os.setpgrp()
      except OSError:
        pass
    threading.Thread(target=_watch_parent, args=(args.parent_pid,), daemon=True,
                     name='jetlink-parent-watch').start()

  if args.dump_spec:
    import json

    from jetlink.spec import spec_from_onnx
    print(json.dumps(spec_from_onnx(args.dump_spec).to_dict()))
    return 0

  backend = select(args.backend, args.device)
  info = backend.describe()
  log.info("backend %s %s on %s, cache %s", info['backend'], info['runtime_version'],
           info['device'], args.cache)
  cache = EngineCache(Path(args.cache), backend)

  if args.build:
    from jetlink.spec import sha256_file, spec_from_onnx
    sha, nbytes = sha256_file(args.build)
    entry = cache.entry(sha)
    log.info("model %s (%d MB) -> %s", sha[:16], nbytes >> 20, entry.path)
    if entry.exists:
      log.info("already built: %s", entry.meta())
      return 0

    # Per stage, not per build: the CoreML stages each run 0 to 1, and a
    # fraction carried over from the last one would swallow every line of the
    # next until it passed the mark the last one finished at.
    seen = {'stage': None, 'frac': 0.0}

    def report(stage, frac, msg):
      if stage != seen['stage']:
        seen['stage'], seen['frac'] = stage, 0.0
      if frac - seen['frac'] >= 0.02 or frac >= 1.0 or frac == 0.0:
        seen['frac'] = frac
        log.info("%-8s %5.1f%%  %s", stage, frac * 100, msg)

    # Carry the spec into the sidecar like a served build does, so the first
    # client to connect loads the artifact instead of reparsing the ONNX for it.
    spec = spec_from_onnx(args.build)
    backend.build(Path(args.build), entry.path, report=report,
                  meta_extra={'spec': spec.to_dict()})
    log.info("built: %s", entry.meta())
    # A served model is what gets preloaded next time; with none on record, the
    # one just built is the best guess. On a Mac that is the difference between
    # a server that starts its nine-minute CoreML load when launched and one
    # that waits for the comma to ask.
    if cache.last_loaded() is None:
      cache.remember_loaded(sha, spec.frame_skip)
    return 0

  from jetlink.server.power import clear_stale_flag
  clear_stale_flag(cache.root)

  opener = OPENERS[args.transport](args)

  host = EngineHost(cache, pick_source(backend.name))
  try:
    _serve(cache, opener, host=host)
  except KeyboardInterrupt:
    log.info("stopped")
  finally:
    host.close()
  return 0


if __name__ == '__main__':
  sys.exit(main())
