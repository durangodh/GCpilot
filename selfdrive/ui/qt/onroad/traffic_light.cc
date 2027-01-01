#include "selfdrive/ui/qt/onroad/traffic_light.h"

#include <QPainterPath>

#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/ui.h"

static void drawCameraSignal(QPainter &p, const cereal::LongitudinalPlan::Reader &plan, int center_x, int top) {
  enum { OFF, NO_JETSON, RESTING, WATCHING };
  enum { NONE, HOLDS, SLOWS, LETS_GO };
  const int state = plan.getCameraSignalState();
  if (state != NO_JETSON && state != WATCHING) return;
  const int color = state == WATCHING ? plan.getCameraSignal() : 0;  // 1 red, 2 green, 3 both
  const int action = plan.getCameraSignalAction();
  const QString text = state == NO_JETSON && action == HOLDS ? QObject::tr("No Jetson · gas at green") :
                       state == NO_JETSON ? QObject::tr("Camera light: no Jetson") :
                       action == HOLDS ? QObject::tr("Waiting for green") :
                       action == SLOWS ? QObject::tr("Slowing down for red") :
                       action == LETS_GO ? QObject::tr("Green, ready to go") : QObject::tr("Camera");

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setFont(InterFont(36, QFont::DemiBold));
  const int d = 52, h = 76, pad = 14;
  const int w = pad + d + 14 + p.fontMetrics().horizontalAdvance(text) + 26;
  const QRectF box(center_x - w / 2.0, top, w, h);
  p.setPen(QPen(QColor(255, 255, 255, action == NONE ? 60 : 170), action == NONE ? 2 : 3));
  p.setBrush(QColor(12, 12, 14, 205));
  p.drawRoundedRect(box, h / 2.0, h / 2.0);
  // one that is not in the newest picture is paler
  const QColor lamps[] = {QColor(74, 80, 88), QColor(235, 52, 44), QColor(40, 205, 95), QColor(255, 170, 30)};
  p.setPen(Qt::NoPen);
  p.setBrush(plan.getCameraSignalHeld() ? lamps[color].darker(190) : lamps[color]);
  p.drawEllipse(QRectF(box.left() + pad, box.center().y() - d / 2.0, d, d));
  p.setPen(QColor(255, 255, 255, color == 0 && action == NONE ? 130 : 235));
  p.drawText(box.adjusted(pad + d + 14, 0, 0, 0), Qt::AlignVCenter | Qt::AlignLeft, text);
  p.restore();
}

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

  const int d = 76, gap = 14, pad = 14;
  const int w = d * 4 + gap * 3 + pad * 2, h = d + pad * 2;
  if (plan_alive) drawCameraSignal(p, plan, center_x, color.isEmpty() ? top : top + h + 12);
  if (color.isEmpty()) return;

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
