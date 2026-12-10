#pragma once

#include <QString>

// What the planner's nav limiter (s20/navi/planner_hook.py) writes to /dev/shm/s20navi_ctrl.json four times a second:
// source cam / section / boost / bump, dist, limit, rear, rear_hold, section_avg, road_limit_kph, apply_kph /
// apply_source (what the speed is held to and why). Shared by both driving screens; the file is read at most 4 times
// a second and is stale after 2 s.
struct NaviCtrl {
  bool fresh = false;
  QString source;
  int dist = 0, limit = 0, road_limit = 0, section_avg = 0;
  bool rear = false, rear_hold = false;
  float apply_kph = 0.f;
  QString apply_source;
};

NaviCtrl readNaviCtrl();
