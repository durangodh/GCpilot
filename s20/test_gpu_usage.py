"""S20 GPU load from the kgsl driver (system/hardware/s20/hardware.py), shown on the driving screen's top line."""
import os

from openpilot.system.hardware.s20 import hardware as hw


def test_read_gpu_busy_formats(tmp_path):
  pct = tmp_path / "gpu_busy_percentage"
  pct.write_text("37 %\n")
  assert hw.read_gpu_busy(str(pct)) == 37.0
  busy = tmp_path / "gpubusy"
  busy.write_text("  250000   1000000\n")
  assert hw.read_gpu_busy(str(busy)) == 25.0
  busy.write_text("0 0\n")
  assert hw.read_gpu_busy(str(busy)) == 0.0


def test_unreadable_driver_gives_minus_one(tmp_path, monkeypatch):
  monkeypatch.setattr(hw, "GPU_BUSY_FILES", (str(tmp_path / "none1"), str(tmp_path / "none2")))
  assert hw.S20().get_gpu_usage_percent() == -1


def test_falls_back_to_gpubusy_and_clamps(tmp_path, monkeypatch):
  busy = tmp_path / "gpubusy"
  busy.write_text("5 4\n")
  monkeypatch.setattr(hw, "GPU_BUSY_FILES", (str(tmp_path / "missing_percentage"), str(busy)))
  assert hw.S20().get_gpu_usage_percent() == 100.0
  assert os.path.exists(busy)
