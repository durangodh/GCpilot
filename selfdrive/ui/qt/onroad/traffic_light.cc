#include "selfdrive/ui/qt/onroad/traffic_light.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainterPath>

#include "common/params.h"
#include "common/timing.h"
#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/ui.h"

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
  if (o.isEmpty() || age < -2.0 || age > 4.0) return last;
  last.fresh = true;
  last.color = o.value("color").toString();
  last.left = o.value("left").toBool(false);
  last.err = o.value("err").toString();
  return last;
}

bool displayOn() {
  static bool on = false;
  static uint64_t read_at = 0;
  const uint64_t now = millis_since_boot();
  if (read_at == 0 || now - read_at >= 1000) {
    read_at = now;
    on = Params().getBool("TldDisplay");
  }
  return on;
}

}  // namespace

void drawTrafficLight(QPainter &p, int center_x, int top) {
  const SubMaster &sm = *(uiState()->sm);
  const auto plan = sm["longitudinalPlan"].getLongitudinalPlan();
  const bool plan_alive = sm.alive("longitudinalPlan");
  const int nav = plan_alive ? plan.getNavSignal() : 0;
  const int model = plan_alive ? plan.getTrafficState() : 0;
  const bool camera_on = displayOn();
  const CameraLight camera = camera_on ? readCameraLight() : CameraLight();

  QString color;
  if (nav == 1) color = "red";
  else if (nav == 2) color = "yellow";
  else if (nav == 3) color = "green";
  else if (!camera.color.isEmpty()) color = camera.color;
  else if (model == 1) color = "red";
  else if (model == 2) color = "green";
  const bool left_on = camera.left;

  const int d = 76, gap = 14, pad = 14;
  const int w = d * 4 + gap * 3 + pad * 2, h = d + pad * 2;
  const QRectF box(center_x - w / 2.0, top, w, h);

  p.save();
  p.setRenderHint(QPainter::Antialiasing);

  QString status;
  if (camera_on && !camera.err.isEmpty()) {
    status = QCoreApplication::translate("TrafficLight", "Traffic light: not working");
  } else if (camera_on && !camera.fresh) {
    status = QCoreApplication::translate("TrafficLight", "Traffic light: getting ready");
  }
  const bool lit = !color.isEmpty() || left_on;
  if (!status.isEmpty()) {
    p.setFont(InterFont(30, QFont::DemiBold));
    p.setPen(QColor(255, 255, 255, 170));
    p.drawText(QRectF(center_x - 400, lit ? top + h + 6 : top, 800, 44), Qt::AlignCenter, status);
  }
  if (!lit) {
    p.restore();
    return;
  }

  p.setPen(QPen(QColor(255, 255, 255, 90), 2));
  p.setBrush(QColor(12, 12, 14, 215));
  p.drawRoundedRect(box, h / 2.0, h / 2.0);

  // left to right as the Korean four-lamp light: red, yellow, left arrow, green
  const QColor red(235, 52, 44), yellow(255, 196, 0), green(40, 205, 95), off(44, 48, 54);
  const struct { bool on; QColor color; bool arrow; } lamps[4] = {
    {color == "red", red, false},
    {color == "yellow", yellow, false},
    {left_on, green, true},
    {color == "green", green, false},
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
