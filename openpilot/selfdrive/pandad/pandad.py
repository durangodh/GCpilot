#!/usr/bin/env python3
# simple pandad wrapper that updates the panda first
import os
import signal
import subprocess
import time

from panda import Panda, PandaDFU
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.hardware import HARDWARE
from openpilot.common.swaglog import cloudlog

S20 = os.getenv("S20") is not None  # s20: Galaxy S20 FE port


def panda_ready() -> bool:
  """Is the panda up and running the firmware we ship?"""
  try:
    # a healthy panda answers on SPI within ~200ms of reset
    if not Panda.wait_for_panda(None, timeout=1):
      cloudlog.warning("no panda found")
      return False
    with Panda(cli=False) as p:
      if p.bootstub:
        cloudlog.warning(f"panda stuck in bootstub, version {p.get_version()}")
        return False
      if not p.up_to_date():
        cloudlog.warning(f"panda firmware out of date, version {p.get_version()}")
        return False
      return True
  except Exception:
    # e.g. SPI protocol mismatch with old firmware
    cloudlog.exception("pandad.panda_check_failed")
    return False


def panda_state_usb() -> str:
  """s20: 'ok', 'flash' (in its bootstub, firmware not ours / out of date, or only in DFU) or 'retry' (not answering
  yet, e.g. coming back after the car was started: a flash then would reset it with the car on, the relay switches and
  the car chimes)"""
  try:
    if not Panda.wait_for_panda(None, timeout=1):
      return "flash" if PandaDFU.list() else "retry"
    with Panda(cli=False) as p:
      if p.bootstub:
        cloudlog.warning(f"panda stuck in bootstub, version {p.get_version()}")
        return "flash"
      if not p.up_to_date():
        cloudlog.warning(f"panda firmware out of date, version {p.get_version()}")
        return "flash"
      return "ok"
  except Exception:
    cloudlog.exception("pandad.panda_check_failed")
    return "retry"


def flash_panda() -> None:
  """Reflash bootstub + app from the ST bootloader. Works from any state the panda can be in."""
  cloudlog.warning("flashing panda")
  HARDWARE.recover_internal_panda()
  assert Panda.wait_for_dfu(None, timeout=5), "panda didn't enter DFU"
  with PandaDFU(None) as dfu:
    dfu.recover()

  assert Panda.wait_for_panda(None, timeout=5), "panda didn't boot into bootstub"
  with Panda(cli=False) as p:
    p.flash()
  cloudlog.warning("done flashing panda")


def flash_panda_usb() -> None:
  """s20: the red (or black) panda is an external USB device, not the board's internal one: the GPIO reset into DFU
  (recover_internal_panda) does nothing here. Flash the app over USB through the panda's bootstub (Panda.flash resets
  into it), or, when the panda only shows up in DFU (no bootstub), write the bootstub first."""
  cloudlog.warning("flashing panda (USB)")
  print("pandad: flashing the panda firmware over USB", flush=True)
  if not Panda.list() and PandaDFU.list():
    with PandaDFU(None) as dfu:
      dfu.recover()
    assert Panda.wait_for_panda(None, timeout=10), "panda didn't boot into bootstub after DFU recover"
  with Panda(cli=False) as p:
    p.flash()
  assert Panda.wait_for_panda(None, timeout=10), "panda didn't come back after flashing"
  with Panda(cli=False) as p:
    if p.bootstub:
      # the bootstub didn't start our firmware: a factory bootstub (e.g. a black panda's) takes only comma-signed
      # firmware, so write ours through the ST bootloader (DFU, entered over USB), then the firmware again
      print("pandad: panda stays in its bootstub, writing the bootstub through DFU", flush=True)
      assert p.recover(timeout=20), "panda didn't enter DFU"
  assert Panda.wait_for_panda(None, timeout=10), "panda didn't come back after flashing"
  cloudlog.warning("done flashing panda (USB)")
  print("pandad: panda firmware flashed", flush=True)


def main() -> None:
  # signal pandad to close the relay and exit
  def signal_handler(signum, frame):
    cloudlog.info(f"Caught signal {signum}, exiting")
    nonlocal do_exit
    do_exit = True
    if process is not None:
      process.send_signal(signal.SIGINT)

  process = None
  do_exit = False
  signal.signal(signal.SIGINT, signal_handler)

  # check health for lost heartbeat
  try:
    for s in Panda.list():
      with Panda(s) as p:
        health = p.health()
        if p.is_internal() and health["heartbeat_lost"]:
          Params().put_bool("PandaHeartbeatLost", True, block=True)
          cloudlog.event("heartbeat lost", deviceState=health)
  except Exception:
    cloudlog.exception("pandad.uncaught_exception")

  count = 0
  unready = 0  # s20: panda checks in a row that got no answer
  waiting = False
  first = True  # s20: pandad's first connection to the panda
  while not do_exit:
    # s20: the panda is an external USB device (OTG), not on the board: while none is plugged in (not even in DFU),
    # wait for one instead of a reset + reflash try (and its traceback) every few seconds
    if S20:
      try:
        plugged = len(Panda.list()) > 0 or len(PandaDFU.list()) > 0
      except Exception:
        plugged = False
      if not plugged:
        if not waiting:
          print("pandad: no panda on USB, waiting for one", flush=True)
          cloudlog.warning("pandad: no panda on USB, waiting")
          waiting = True
        time.sleep(1)
        continue
      if waiting:
        print("pandad: panda plugged in", flush=True)
        waiting = False
    try:
      cloudlog.event("pandad.flash_and_connect", count=count)
      count += 1

      HARDWARE.reset_internal_panda()
      if S20:
        # flash only a panda that needs it; one that does not answer yet is asked again (flashed after ~5 s of that:
        # firmware it cannot talk to)
        state = panda_state_usb()
        if state == "retry":
          unready += 1
          if unready < 5:
            time.sleep(1)
            continue
        unready = 0
        if state != "ok":
          flash_panda_usb()
          assert panda_ready(), "panda not ready after flashing"
      elif not panda_ready():
        flash_panda()
        assert panda_ready(), "panda not ready after flashing"

      if S20:  # the panda's state on each connection; a clean start (reset) on the first one with the car off
        from s20.pandad_hook import on_connect
        on_connect(first)
        first = False

      # run real pandad
      os.environ['MANAGER_DAEMON'] = 'pandad'
      process = subprocess.Popen(["./pandad"], cwd=os.path.join(BASEDIR, "openpilot/selfdrive/pandad"))
      rc = process.wait()
      if S20 and not do_exit:  # the panda dropped out (unplugged, car off, no answer): written down with the reconnects
        from s20.pandad_hook import write_log
        write_log(f"pandad exited (code {rc}): the panda dropped out, connecting again")
    except Exception:
      cloudlog.exception("pandad.uncaught_exception")


if __name__ == "__main__":
  main()
