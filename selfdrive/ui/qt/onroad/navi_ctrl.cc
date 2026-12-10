#include "selfdrive/ui/qt/onroad/navi_ctrl.h"

#include <algorithm>
#include <cmath>

#include <QDateTime>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>

#include "common/timing.h"

NaviCtrl readNaviCtrl() {
  static NaviCtrl last;
  static uint64_t read_at = 0;
  const uint64_t now = millis_since_boot();
  if (read_at != 0 && now - read_at < 250) return last;
  read_at = now;
  last = NaviCtrl();
  QFile f("/dev/shm/s20navi_ctrl.json");
  if (!f.open(QIODevice::ReadOnly)) return last;
  const QJsonObject o = QJsonDocument::fromJson(f.readAll()).object();
  const double age = QDateTime::currentMSecsSinceEpoch() / 1000.0 - o.value("t").toDouble(0);
  if (o.isEmpty() || age < -2.0 || age > 2.0) return last;
  last.fresh = true;
  last.source = o.value("source").toString();
  last.dist = std::max(0, (int)std::lround(o.value("dist").toDouble(0)));
  last.limit = std::max(0, (int)std::lround(o.value("limit").toDouble(0)));
  last.road_limit = std::max(0, (int)std::lround(o.value("road_limit_kph").toDouble(0)));
  last.section_avg = std::max(0, (int)std::lround(o.value("section_avg").toDouble(0)));
  last.rear = o.value("rear").toBool(false);
  last.rear_hold = o.value("rear_hold").toBool(false);
  last.apply_kph = (float)o.value("apply_kph").toDouble(0);
  last.apply_source = o.value("apply_source").toString();
  return last;
}
