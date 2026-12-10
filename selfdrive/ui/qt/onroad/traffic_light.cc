#include "selfdrive/ui/qt/onroad/traffic_light.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainterPath>

#include "common/timing.h"
#include "selfdrive/ui/qt/util.h"

namespace {

struct CameraLight {
  bool fresh = false;
  QString color, err;
  bool left = false;
};

CameraLight readCameraLight() {
  static CameraLight last;
  static uint64_t read_at = 0;
  const uint64_t now = millis_since_boot();
  if (read_at != 0 && now - read_at < 250) return last;
  read_at = now;
  last = CameraLight();
  QFile f("/dev/shm/s20tld.json");
  if (!f.open(QIODevice::ReadOnly)) return last;
  const QJsonObject o = QJsonDocument::fromJson(f.read(4096)).object();
  const double age = QDateTime::currentMSecsSinceEpoch() / 1000.0 - o.value("t").toDouble(0);
  if (o.isEmpty() || age < -2.0 || age > 1.5) return last;
  last.fresh = true;
  last.color = o.value("color").toString();
  last.left = o.value("left").toBool(false);
  last.err = o.value("err").toString();
  return last;
}

}  // namespace

void drawCameraTrafficLight(QPainter &p, int center_x, int top) {
  const CameraLight light = readCameraLight();
  if (!light.fresh) return;

  const int d = 76, gap = 14, pad = 14;
  const int w = d * 4 + gap * 3 + pad * 2, h = d + pad * 2;
  const QRectF box(center_x - w / 2.0, top, w, h);

  p.save();
  p.setRenderHint(QPainter::Antialiasing);

  if (light.color.isEmpty() && !light.left) {
    if (!light.err.isEmpty()) {  // the detector could not start or failed: a small line while it lasts
      p.setFont(InterFont(34, QFont::DemiBold));
      p.setPen(QColor(255, 255, 255, 170));
      p.drawText(QRectF(center_x - 400, top, 800, 50), Qt::AlignCenter,
                 QCoreApplication::translate("TrafficLight", "Traffic light: not working"));
    }
    p.restore();
    return;
  }

  p.setPen(QPen(QColor(255, 255, 255, 90), 2));
  p.setBrush(QColor(12, 12, 14, 215));
  p.drawRoundedRect(box, h / 2.0, h / 2.0);

  // left to right as the Korean four-lamp light: red, yellow, left arrow, green
  const QColor red(235, 52, 44), yellow(255, 196, 0), green(40, 205, 95), off(44, 48, 54);
  const struct { bool on; QColor color; bool arrow; } lamps[4] = {
    {light.color == "red", red, false},
    {light.color == "yellow", yellow, false},
    {light.left, green, true},
    {light.color == "green", green, false},
  };
  for (int i = 0; i < 4; i++) {
    const QRectF c(box.left() + pad + i * (d + gap), top + pad, d, d);
    const QPointF m = c.center();
    p.setPen(Qt::NoPen);
    if (lamps[i].on && !lamps[i].arrow) {
      QColor glow = lamps[i].color;
      glow.setAlpha(90);
      p.setBrush(glow);
      p.drawEllipse(c.adjusted(-7, -7, 7, 7));
    }
    p.setBrush(lamps[i].on && !lamps[i].arrow ? lamps[i].color : off);
    p.drawEllipse(c);
    if (lamps[i].arrow) {
      const QColor a = lamps[i].on ? lamps[i].color : QColor(255, 255, 255, 40);
      p.setPen(QPen(a, 9, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
      p.drawLine(m + QPointF(22, 0), m + QPointF(-18, 0));
      const QPointF head[] = {m + QPointF(-4, -17), m + QPointF(-22, 0), m + QPointF(-4, 17)};
      p.drawPolyline(head, 3);
    }
  }
  p.restore();
}
