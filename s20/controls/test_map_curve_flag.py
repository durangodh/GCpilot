import json

from openpilot.selfdrive.controls.neokii.speed_controller import map_curve_ok


def test_map_curve_ok_reads_the_planner_file(tmp_path):
  p = tmp_path / "ctrl.json"
  assert not map_curve_ok(str(p), now=100.0)  # no file
  p.write_text(json.dumps({"map_curve_ok": True, "t": 100.0}))
  assert map_curve_ok(str(p), now=101.0)
  assert not map_curve_ok(str(p), now=103.0)  # stale
  p.write_text(json.dumps({"map_curve_ok": False, "t": 100.0}))
  assert not map_curve_ok(str(p), now=100.5)
  p.write_text("{broken")
  assert not map_curve_ok(str(p), now=100.0)
