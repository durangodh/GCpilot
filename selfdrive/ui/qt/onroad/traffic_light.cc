#include "selfdrive/ui/qt/onroad/traffic_light.h"

#include <QPainterPath>

#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/ui.h"

void drawTrafficLight(QPainter &p, int center_x, int top) {
  const SubMaster &sm = *(uiState()->sm);
  const auto plan = sm["longitudinalPlan"].getLongitudinalPlan();
  const bool plan_alive = sm.alive("longitudinalPlan");
  const int nav = plan_alive ? plan.getNavSignal() : 0;
  const int model = plan_alive ? plan.getTrafficState() : 0;

  QString color;
  if (nav == 1) color = "red";
  else if (nav == 2) color = "yellow";
  else if (nav == 3) color = "green";
  else if (model == 1) color = "red";
  else if (model == 2) color = "green";

  if (color.isEmpty()) return;

  const int d = 76, gap = 14, pad = 14;
  const int w = d * 4 + gap * 3 + pad * 2, h = d + pad * 2;
  const QRectF box(center_x - w / 2.0, top, w, h);

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(QPen(QColor(255, 255, 255, 90), 2));
  p.setBrush(QColor(12, 12, 14, 215));
  p.drawRoundedRect(box, h / 2.0, h / 2.0);

  // left to right as the Korean four-lamp light: red, yellow, left arrow, green
  const QColor red(235, 52, 44), yellow(255, 196, 0), green(40, 205, 95), off(44, 48, 54);
  const struct { bool on; QColor color; bool arrow; } lamps[4] = {
    {color == "red", red, false},
    {color == "yellow", yellow, false},
    {false, green, true},  // the left arrow: no source tells it yet, dark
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
