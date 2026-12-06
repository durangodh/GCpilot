#!/bin/bash
# Build and flash the Genesis DH M-CAN gateway firmware (panda/board/drivers/s20_mcan_gateway.h, from s20/patches/panda_s20.patch)
# onto the SPARE black panda. Only the spare panda may be connected, and pandad must not run (it would flash the normal
# firmware back): on the S20, unplug the main panda and stop openpilot first. Works the same on a Linux PC with this
# repository, its submodules and arm-none-eabi-gcc.
#   bash s20/tools/flash_mcan_gw.sh          # gateway
#   bash s20/tools/flash_mcan_gw.sh --diag   # gateway + 0x7F0/0x7F1 counters once a second on every bus
set -e
cd "$(dirname "$0")/../.."
ROOT=$PWD

NAME=panda_mcan_gw
export MCAN_GATEWAY=1
if [ "$1" = "--diag" ]; then
  NAME=panda_mcan_gw_diag
  export MCAN_GW_DIAG=1
fi

if pgrep -f "pandad" >/dev/null 2>&1; then
  echo "pandad is running: stop openpilot first (it would flash the normal panda firmware back)"
  exit 1
fi

[ -f .venv/bin/activate ] && source .venv/bin/activate
export PYTHONPATH="$ROOT:$ROOT/opendbc_repo"

# the gateway lives in the S20 panda patch
[ -f panda/board/drivers/s20_mcan_gateway.h ] || bash s20/apply_patches.sh

# the normal firmware and our bootstub too: a factory bootstub takes only comma-signed firmware, so a first flash goes
# through DFU (our bootstub + the normal firmware), then the gateway
(cd panda && scons -u -j"$(nproc)" board/obj/$NAME.bin.signed board/obj/panda.bin.signed board/obj/bootstub.panda.bin)

python3 - "$ROOT/panda/board/obj/$NAME.bin.signed" <<'PY'
import sys
from panda import Panda, PandaDFU

fn = sys.argv[1]
pandas, dfus = Panda.list(), PandaDFU.list()
if len(pandas) + len(dfus) != 1:
  raise SystemExit(f"connect exactly one panda (the spare black panda), found {pandas} and in DFU {dfus}")

if dfus:
  print("panda in DFU: writing the bootstub")
  with PandaDFU(dfus[0]) as dfu:
    dfu.recover()
  assert Panda.wait_for_panda(None, timeout=10), "panda didn't boot into the bootstub"

with Panda(cli=False) as p:
  hw = p.get_type()
  if hw != Panda.HW_TYPE_BLACK:
    raise SystemExit(f"not a black panda (hw type {hw!r}): the gateway is a black panda (STM32F4) build")
  print("flashing the M-CAN gateway to", p.get_usb_serial())
  p.flash(fn)

assert Panda.wait_for_panda(None, timeout=10), "panda didn't come back after flashing"
with Panda(cli=False) as p:
  if p.bootstub:
    print("panda stays in its bootstub (factory bootstub): writing ours through DFU")
    assert p.recover(timeout=20), "panda didn't enter DFU"
    p.flash(fn)

assert Panda.wait_for_panda(None, timeout=10), "panda didn't come back after flashing"
with Panda(cli=False) as p:
  assert not p.bootstub, "panda still in its bootstub"
  print("done:", p.get_version())
PY
