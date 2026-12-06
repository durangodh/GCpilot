"""The spare panda M-CAN gateway's forwarding rules (panda/board/drivers/s20_mcan_gateway.h, from the S20 panda patch),
compiled for the host with a fake microsecond timer."""
import ctypes
import os
import shutil
import subprocess
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HEADER = os.path.join(ROOT, "panda", "board", "drivers", "s20_mcan_gateway.h")

HARNESS = r"""
#include <stdint.h>
#include <stdbool.h>
static uint32_t now_us = 0U;
static uint32_t microsecond_timer_get(void) { return now_us; }
static uint32_t get_ts_elapsed(uint32_t ts, uint32_t ts_last) { return ts - ts_last; }
#include "s20_mcan_gateway.h"
void gw_set_time(uint32_t t) { now_us = t; }
int gw_fwd(uint8_t bus, uint32_t addr) { return s20_mcan_gw_fwd(bus, addr); }
"""

CAR, HUD, OTHER = 0, 1, 2


@pytest.fixture
def gw():
  if not os.path.exists(HEADER):
    pytest.skip("panda patch not applied (bash s20/apply_patches.sh)")
  cc = shutil.which("gcc") or shutil.which("cc")
  if cc is None:
    pytest.skip("no host C compiler")
  with tempfile.TemporaryDirectory() as d:
    src = os.path.join(d, "gw.c")
    with open(src, "w") as f:
      f.write(HARNESS)
    lib = os.path.join(d, "gw.so")
    subprocess.check_call([cc, "-shared", "-fPIC", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                           "-DSTM32F4", "-DMCAN_GATEWAY", "-I", os.path.dirname(HEADER), "-o", lib, src])
    g = ctypes.CDLL(lib)
    g.gw_fwd.argtypes = [ctypes.c_uint8, ctypes.c_uint32]
    g.gw_set_time.argtypes = [ctypes.c_uint32]
    g.gw_set_time(1_000_000)
    yield g


def test_default_sides_forward_everything(gw):
  assert gw.gw_fwd(CAR, 0x4F1) == HUD
  assert gw.gw_fwd(HUD, 0x4F1) == CAR
  assert gw.gw_fwd(OTHER, 0x4F1) == -1


def test_avn_guidance_passes_without_ours(gw):
  for addr in (0x115, 0x123, 0x1E5, 0x4A9):
    assert gw.gw_fwd(CAR, addr) == HUD


def test_our_guidance_blocks_the_avn_for_300_ms(gw):
  assert gw.gw_fwd(HUD, 0x115) == -1  # ours: kept on the HUD side
  assert gw.gw_fwd(CAR, 0x115) == -1
  assert gw.gw_fwd(CAR, 0x4A9) == -1  # the text follows the turn-by-turn frame
  assert gw.gw_fwd(CAR, 0x123) == HUD  # not ours (yet)
  gw.gw_set_time(1_000_000 + 299_000)
  assert gw.gw_fwd(CAR, 0x115) == -1
  gw.gw_set_time(1_000_000 + 301_000)
  assert gw.gw_fwd(CAR, 0x115) == HUD  # ours stopped: stock guidance again
  assert gw.gw_fwd(CAR, 0x4A9) == HUD


def test_sides_learned_from_nm_frames_and_kept(gw):
  gw.gw_fwd(2, 0x440)  # car NM ring on bus 2
  gw.gw_fwd(0, 0x454)  # HUD NM on bus 0
  assert gw.gw_fwd(2, 0x4F1) == 0
  assert gw.gw_fwd(0, 0x4F1) == 2
  assert gw.gw_fwd(1, 0x4F1) == -1
  gw.gw_set_time(10_000_000)  # NM frames gone: the learned pair stays
  assert gw.gw_fwd(2, 0x4F1) == 0
  assert gw.gw_fwd(0, 0x115) == -1


def test_hud_nm_on_the_car_bus_is_not_the_hud(gw):
  gw.gw_fwd(0, 0x441)
  gw.gw_fwd(0, 0x454)  # a bus with the car NM ring is never the HUD side
  gw.gw_fwd(2, 0x454)
  assert gw.gw_fwd(0, 0x4F1) == 2
  assert gw.gw_fwd(2, 0x4F1) == 0
