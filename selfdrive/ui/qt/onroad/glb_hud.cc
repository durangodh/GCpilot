#include "selfdrive/ui/qt/onroad/glb_hud.h"
#include "selfdrive/ui/qt/onroad/navi_ctrl.h"
#include "selfdrive/ui/qt/onroad/traffic_light.h"
#include "selfdrive/ui/qt/screenrecorder/screenrecorder.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <initializer_list>
#include <string>

#include <QDateTime>
#include <QFile>
#include <cstring>
#include <QFileInfo>
#include <QFontDatabase>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkInterface>
#include <QPainterPath>

#include "common/params.h"
#include "common/timing.h"
#include "selfdrive/ui/qt/util.h"

// Ported from g_blinker (selfdrive/ui/qt/onroad.cc, onroad_navi.inc). Coordinates are its EON pixels, relative to the
// camera view (the screen inside the 20 px border), as there. What a g_blinker message field became on this ROM is
// noted where it is read.

namespace {

const QColor CT_WHITE(255, 255, 255, 255);
inline QColor blackA(int a) { return QColor(0, 0, 0, a); }
inline QColor whiteA(int a) { return QColor(255, 255, 255, a); }

constexpr int HEADER_H = 420;  // g_blinker header_h

// on request every style a step heavier than asked (Regular -> Medium ... ExtraBold -> Black)
QFont glbFontOf(int size, const char *style) {
  static const char *steps[][2] = {{"Regular", "Medium"}, {"Medium", "SemiBold"}, {"SemiBold", "Bold"},
                                   {"Bold", "ExtraBold"}, {"ExtraBold", "Black"}};
  const char *heavier = style;
  for (const auto &st : steps) {
    if (std::strcmp(style, st[0]) == 0) { heavier = st[1]; break; }
  }
  QFont f("Open Sans");
  f.setPixelSize(size);
  f.setStyleName(heavier);
  return f;
}

// g_blinker configFont(p, "Open Sans", size, style)
void glbFont(QPainter &p, int size, const char *style) {
  p.setFont(glbFontOf(size, style));
}

// x = horizontal centre, y = bottom of the text box (nanovg NVG_ALIGN_CENTER | NVG_ALIGN_BOTTOM)
void ctText(QPainter &p, int x, int y, const QString &text, int size, const QColor &color, bool bold = true,
            bool shadow = false) {
  if (text.isEmpty()) return;
  glbFont(p, size, bold ? "Bold" : "Regular");
  const int h = (int)(size * 1.55f);
  const QRect r(x - 700, y - h, 1400, h);
  if (shadow) {
    p.setPen(blackA(200));
    p.drawText(r.translated(3, 4), Qt::AlignHCenter | Qt::AlignBottom, text);
  }
  p.setPen(color);
  p.drawText(r, Qt::AlignHCenter | Qt::AlignBottom, text);
}

// text in the middle of a box
void ctTextIn(QPainter &p, const QRect &box, const QString &text, int size, const QColor &color, bool bold = true) {
  if (text.isEmpty()) return;
  glbFont(p, size, bold ? "Bold" : "Regular");
  const QFontMetrics fm(p.font());
  int cap = fm.capHeight();
  if (cap <= 0) cap = (int)(fm.ascent() * 0.72f);
  const int w = fm.boundingRect(text).width();
  const int baseline = box.center().y() + cap / 2;
  p.setPen(color);
  p.drawText(box.x() + (box.width() - w) / 2, baseline, text);
}

QColor tpmsColor(float tpms) {
  if (tpms < 5 || tpms > 60) return QColor(255, 255, 255, 220);  // N/A
  if (tpms < 31) return QColor(255, 90, 90, 220);
  return QColor(255, 255, 255, 220);
}

QString tpmsText(float tpms) {
  if (tpms < 5 || tpms > 60) return "";
  return QString::number((int)std::round(tpms));
}

// g_blinker's top line shows the EON's Wi-Fi address (deviceState.wifiIpAddress); this ROM's deviceState has none, so
// the phone's IPv4 on the car's network as the sidebar finds it: Wi-Fi, its own hotspot, USB; never mobile data
QString deviceAddress() {
  static QString cached;
  static uint64_t read_at = 0;
  const uint64_t now = millis_since_boot();
  if (read_at != 0 && now - read_at < 2000) return cached;
  read_at = now;
  QString best;
  int best_rank = 99;
  for (const QNetworkInterface &iface : QNetworkInterface::allInterfaces()) {
    const auto flags = iface.flags();
    if (!(flags & QNetworkInterface::IsUp) || (flags & QNetworkInterface::IsLoopBack)) continue;
    const QString n = iface.name();
    int rank = 3;
    if (n == "wlan0") rank = 0;
    else if (n.startsWith("wlan") || n.startsWith("swlan") || n.startsWith("ap")) rank = 1;
    else if (n.startsWith("rndis") || n.startsWith("usb") || n.startsWith("eth")) rank = 2;
    else if (n.startsWith("rmnet") || n.startsWith("ccmni") || n.startsWith("dummy") || n.startsWith("tun")) continue;
    for (const QNetworkAddressEntry &e : iface.addressEntries()) {
      if (e.ip().protocol() == QAbstractSocket::IPv4Protocol && rank < best_rank) {
        best = e.ip().toString();
        best_rank = rank;
      }
    }
  }
  cached = best;
  return cached;
}

int paramInt(Params &params, const char *key, int def) {
  const std::string v = params.get(key);
  return v.empty() ? def : std::atoi(v.c_str());
}

// g_blinker read the nav speed camera from roadLimitSpeed, else from CruiseHelper (carControl.sccSmoother.naviCam*).
// Here naviData, else the planner's nav limiter file (readNaviCtrl, navi_ctrl.h).

// the camera / section / bump the screen shows: naviData first, the limiter's file when naviData has none
struct SpeedCamera {
  int cam_limit = 0, cam_dist = 0, cam_type = 0;
  bool cam_rear = false, cam_rear_hold = false;
  int sec_limit = 0, sec_dist = 0, sec_avg = 0;
  int road_limit = 0;
};

SpeedCamera speedCamera(const SubMaster &sm) {
  const auto navi = sm["naviData"].getNaviData();
  SpeedCamera c;
  c.cam_limit = navi.getCamLimitSpeed();
  c.cam_dist = navi.getCamLimitSpeedLeftDist();
  c.cam_type = navi.getCamType();
  c.sec_limit = navi.getSectionLimitSpeed();
  c.sec_dist = navi.getSectionLeftDist();
  c.sec_avg = navi.getSectionAvgSpeed();
  c.road_limit = navi.getRoadLimitSpeed();

  const NaviCtrl ctrl = readNaviCtrl();
  if (ctrl.fresh) {
    if (c.cam_dist <= 0 && ctrl.dist > 0) {
      if (ctrl.source == "bump") {
        c.cam_type = 22;  // g_blinker's speed bump camera type
        c.cam_dist = ctrl.dist;
        c.cam_limit = ctrl.limit;
      } else if (ctrl.source == "cam" && ctrl.limit > 0) {
        c.cam_limit = ctrl.limit;
        c.cam_dist = ctrl.dist;
        c.cam_type = 0;
        c.cam_rear = ctrl.rear;
        c.cam_rear_hold = ctrl.rear_hold;
      }
    }
    if (c.sec_dist <= 0 && (ctrl.source == "section" || ctrl.source == "boost") && ctrl.dist > 0 && ctrl.limit > 0) {
      c.sec_limit = ctrl.limit;
      c.sec_dist = ctrl.dist;
      c.sec_avg = ctrl.section_avg;
    }
    if (c.road_limit <= 0) c.road_limit = ctrl.road_limit;
  }
  return c;
}

QString naviDistanceText(int meters) {
  if (meters < 0) return QString();
  if (meters < 1000) return QString("%1 m").arg(meters);
  return QString("%1 km").arg(meters / 1000.0, 0, 'f', meters < 10000 ? 1 : 0);
}

enum class TurnDirection {
  STRAIGHT, LEFT, RIGHT, STRAIGHT_LEFT, STRAIGHT_RIGHT, LEFT_RIGHT,
  UTURN, SLIGHT_LEFT, SLIGHT_RIGHT, ARRIVE
};

enum class NavigationKind { NONE, TURN, FORK, UTURN, ROTARY };

bool navigationTypeIn(int type, std::initializer_list<int> types) {
  return std::find(types.begin(), types.end(), type) != types.end();
}

NavigationKind navigationKind(int type, const QString &text, int *direction) {
  *direction = 0;
  if (navigationTypeIn(type, {12, 16})) {
    *direction = -1;
    return NavigationKind::TURN;
  }
  if (navigationTypeIn(type, {13, 19})) {
    *direction = 1;
    return NavigationKind::TURN;
  }
  if (navigationTypeIn(type, {7, 17, 44, 75, 76, 102, 105, 112, 115, 118})) {
    *direction = -1;
    return NavigationKind::FORK;
  }
  if (navigationTypeIn(type, {6, 43, 73, 74, 101, 104, 111, 114, 117, 123, 124})) {
    *direction = 1;
    return NavigationKind::FORK;
  }
  if (type == 14) {
    *direction = -1;
    return NavigationKind::UTURN;
  }
  if (type >= 131 && type <= 142) return NavigationKind::ROTARY;

  const QString lower = text.toLower();
  if (lower.contains(QString::fromUtf8("유턴")) || lower.contains("u-turn") || lower.contains("uturn")) {
    *direction = -1;
    return NavigationKind::UTURN;
  }
  const bool fork = lower.contains(QString::fromUtf8("분기")) ||
                    lower.contains(QString::fromUtf8("진출")) || lower.contains("fork");
  if (lower.contains(QString::fromUtf8("좌회전")) || lower.contains(QString::fromUtf8("왼쪽")) || lower.contains("left")) {
    *direction = -1;
    return fork ? NavigationKind::FORK : NavigationKind::TURN;
  }
  if (lower.contains(QString::fromUtf8("우회전")) || lower.contains(QString::fromUtf8("오른쪽")) || lower.contains("right")) {
    *direction = 1;
    return fork ? NavigationKind::FORK : NavigationKind::TURN;
  }
  return NavigationKind::NONE;
}

TurnDirection turnDirection(int type, const QString &text) {
  const QString value = text.toLower();
  if (type == 20) return TurnDirection::STRAIGHT_LEFT;
  if (type == 21) return TurnDirection::STRAIGHT_RIGHT;
  if (type == 22) return TurnDirection::LEFT_RIGHT;
  if (value.contains(QString::fromUtf8("유턴")) || value.contains("u-turn") || type == 14) return TurnDirection::UTURN;
  if (value.contains(QString::fromUtf8("목적지")) || value.contains(QString::fromUtf8("도착")) || type == 2) return TurnDirection::ARRIVE;
  if (value.contains(QString::fromUtf8("왼쪽 방향")) || value.contains(QString::fromUtf8("좌측 방향")) ||
      value.contains(QString::fromUtf8("비스듬히 왼쪽")) || type == 16 || type == 17) return TurnDirection::SLIGHT_LEFT;
  if (value.contains(QString::fromUtf8("오른쪽 방향")) || value.contains(QString::fromUtf8("우측 방향")) ||
      value.contains(QString::fromUtf8("비스듬히 오른쪽")) || type == 18 || type == 19) return TurnDirection::SLIGHT_RIGHT;
  if (value.contains(QString::fromUtf8("좌회전")) || value.contains(QString::fromUtf8("왼쪽")) || type == 12) return TurnDirection::LEFT;
  if (value.contains(QString::fromUtf8("우회전")) || value.contains(QString::fromUtf8("오른쪽")) || type == 13) return TurnDirection::RIGHT;
  return TurnDirection::STRAIGHT;
}

// vector turn arrow, only when a turn picture did not load
void drawTurnArrow(QPainter &p, const QRect &box, int type, const QString &text, const QColor &color, int width) {
  const TurnDirection direction = turnDirection(type, text);
  const QPointF c = box.center();
  const qreal s = std::min(box.width(), box.height()) * 0.34;
  QPainterPath path;
  if (direction == TurnDirection::ARRIVE) {
    p.setPen(QPen(color, width));
    p.setBrush(color);
    p.drawEllipse(c, s * 0.45, s * 0.45);
    p.setBrush(Qt::NoBrush);
    p.drawEllipse(c, s * 0.85, s * 0.85);
    return;
  } else if (direction == TurnDirection::STRAIGHT_LEFT || direction == TurnDirection::STRAIGHT_RIGHT ||
             direction == TurnDirection::LEFT_RIGHT) {
    const bool draw_straight = direction != TurnDirection::LEFT_RIGHT;
    const bool draw_left = direction == TurnDirection::STRAIGHT_LEFT || direction == TurnDirection::LEFT_RIGHT;
    const bool draw_right = direction == TurnDirection::STRAIGHT_RIGHT || direction == TurnDirection::LEFT_RIGHT;
    if (draw_straight) {
      path.moveTo(c.x(), c.y() + s);
      path.lineTo(c.x(), c.y() - s);
      path.moveTo(c.x() - s * 0.35, c.y() - s * 0.6);
      path.lineTo(c.x(), c.y() - s);
      path.lineTo(c.x() + s * 0.35, c.y() - s * 0.6);
    }
    if (draw_left) {
      path.moveTo(c.x(), c.y() + s * 0.25);
      path.lineTo(c.x(), c.y() - s * 0.15);
      path.lineTo(c.x() - s, c.y() - s * 0.15);
      path.moveTo(c.x() - s * 0.55, c.y() - s * 0.5);
      path.lineTo(c.x() - s, c.y() - s * 0.15);
      path.lineTo(c.x() - s * 0.55, c.y() + s * 0.2);
    }
    if (draw_right) {
      path.moveTo(c.x(), c.y() + s * 0.25);
      path.lineTo(c.x(), c.y() - s * 0.15);
      path.lineTo(c.x() + s, c.y() - s * 0.15);
      path.moveTo(c.x() + s * 0.55, c.y() - s * 0.5);
      path.lineTo(c.x() + s, c.y() - s * 0.15);
      path.lineTo(c.x() + s * 0.55, c.y() + s * 0.2);
    }
  } else if (direction == TurnDirection::UTURN) {
    path.moveTo(c.x() + s * 0.55, c.y() + s);
    path.lineTo(c.x() + s * 0.55, c.y() - s * 0.25);
    path.cubicTo(c.x() + s * 0.55, c.y() - s, c.x() - s * 0.65, c.y() - s, c.x() - s * 0.65, c.y() - s * 0.2);
    path.moveTo(c.x() - s, c.y() - s * 0.35);
    path.lineTo(c.x() - s * 0.65, c.y() + s * 0.05);
    path.lineTo(c.x() - s * 0.3, c.y() - s * 0.35);
  } else {
    qreal dx = 0.0;
    if (direction == TurnDirection::LEFT) dx = -s;
    else if (direction == TurnDirection::RIGHT) dx = s;
    else if (direction == TurnDirection::SLIGHT_LEFT) dx = -s * 0.7;
    else if (direction == TurnDirection::SLIGHT_RIGHT) dx = s * 0.7;
    path.moveTo(c.x(), c.y() + s);
    if (direction == TurnDirection::LEFT || direction == TurnDirection::RIGHT) {
      path.lineTo(c.x(), c.y() - s * 0.2);
      path.lineTo(c.x() + dx, c.y() - s * 0.2);
    } else {
      path.lineTo(c.x() + dx, c.y() - s);
    }
    const QPointF tip = path.currentPosition();
    const qreal side = dx < 0 ? 1.0 : (dx > 0 ? -1.0 : 0.0);
    if (dx == 0.0) {
      path.moveTo(tip.x() - s * 0.35, tip.y() + s * 0.4);
      path.lineTo(tip);
      path.lineTo(tip.x() + s * 0.35, tip.y() + s * 0.4);
    } else {
      path.moveTo(tip.x() + side * s * 0.05, tip.y() + s * 0.45);
      path.lineTo(tip);
      path.lineTo(tip.x() + side * s * 0.45, tip.y() + s * 0.05);
    }
  }
  p.setBrush(Qt::NoBrush);
  p.setPen(QPen(color, width, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
  p.drawPath(path);
}

// a cached layer redrawn every 200 ms (g_blinker draws its text lines this way)
template <class F>
void drawCached(QPainter &p, QImage &cache, uint64_t &last_render, const QRect &area, F content) {
  const uint64_t now = millis_since_boot();
  const bool invalid = cache.isNull() || cache.size() != area.size();
  if (invalid) cache = QImage(area.size(), QImage::Format_ARGB32_Premultiplied);
  if (invalid || now - last_render >= 200) {
    cache.fill(Qt::transparent);
    QPainter cp(&cache);
    cp.setRenderHint(QPainter::Antialiasing);
    cp.setRenderHint(QPainter::TextAntialiasing);
    cp.translate(-area.x(), -area.y());
    content(cp);
    cp.end();
    last_render = now;
  }
  p.drawImage(area.topLeft(), cache);
}

}  // namespace


GlbHudRenderer::GlbHudRenderer() {
  // g_blinker's fonts
  static const bool fonts_loaded = []() {
    for (const char *f : {"opensans_regular.ttf", "opensans_bold.ttf", "opensans_semibold.ttf"}) {
      QFontDatabase::addApplicationFont(QString("../assets/fonts/") + f);
    }
    return true;
  }();
  (void)fonts_loaded;

  ic_speed_bg = QPixmap("../assets/images/speed_bg.png");
  ic_brand = QPixmap("../assets/images/brand_badge.png").scaledToWidth(300, Qt::SmoothTransformation);
  ic_speed_bump = QPixmap("../assets/images/speed_bump.png");
  ic_turn_l = QPixmap("../assets/images/turn_l.png");
  ic_turn_r = QPixmap("../assets/images/turn_r.png");
  ic_turn_u = QPixmap("../assets/images/turn_u.png");
  ic_fork_l = QPixmap("../assets/images/lane_change_l.png");
  ic_fork_r = QPixmap("../assets/images/lane_change_r.png");
}

void GlbHudRenderer::readParams() {
  const uint64_t now = millis_since_boot();
  if (param_read_at != 0 && now - param_read_at < 1000) return;
  param_read_at = now;
  Params params;
  noo_enabled = paramInt(params, "NavigationOnOpenpilot", 0) != 0;
  steer_mode = paramInt(params, "UseLanelines", 0);
  bump_speed = paramInt(params, "AutoNaviSpeedBumpSpeed", 35);
  if (bump_speed < 10 || bump_speed > 100) bump_speed = 35;
  show_gear_animation = paramInt(params, "ShowGearAnimation", 1);
  show_left_hud = paramInt(params, "S20ShowLeftHud", 1);
  show_navi_panel = paramInt(params, "S20ShowNaviPanel", 1);
  show_path_status_color = paramInt(params, "ShowPathStatusColor", 1);
  show_map_image = paramInt(params, "ShowMapboxMap", 1);
  show_route_map_always = paramInt(params, "ShowRouteMapAlways", 0);
}

void GlbHudRenderer::draw(QPainter &p, const QRect &rect, const GlbModelData &model) {
  surface = rect;
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(Qt::NoPen);
  p.setOpacity(1.);

  // header gradient
  QLinearGradient bg(0, HEADER_H - (HEADER_H / 2.5), 0, HEADER_H);
  bg.setColorAt(0, QColor::fromRgbF(0, 0, 0, 0.45));
  bg.setColorAt(1, QColor::fromRgbF(0, 0, 0, 0));
  p.fillRect(0, 0, width(), HEADER_H, bg);

  readParams();
  blink_timer = ((uint64_t)millis_since_boot() / 100) % 16;  // g_blinker: +1 a frame at 10 fps, mod 16

  if (model.valid) {
    drawLaneLines(p, model);
    drawLead(p, model);
  }
  updateNavi();
  drawNaviPanel(p);
  drawMainHud(p);
  drawInfoLine(p);
  drawTrafficLight(p, width() / 2, 16);  // the nav / driving model's traffic light, top middle
  // bottom tuning line (TP / LTP / AO / SAD / LAD): left out on request; its steering mode dot (lane lines blue, e2e
  // yellow) just right of the left panel's bottom (drawMainHud's QRect panel(20, 20, 476, height() - 36)), at the
  // bottom middle when that panel is off
  if (show_left_hud) drawSteerModeDot(p, QPoint(20 + 476 + 50, 20 + (height() - 36) - 30));
  else               drawSteerModeDot(p, QPoint(width() / 2, height() - 44));
  drawBottomIcons(p);
  // the ESP32 blinker status is on the HUD only (left off this screen on request)
  drawTextAnim(p);  // the popup always on top

  p.restore();
}

void GlbHudRenderer::drawLaneLines(QPainter &painter, const GlbModelData &model) {
  painter.save();
  painter.setPen(Qt::NoPen);

  // lane lines
  for (int i = 0; i < std::size(model.lane_lines); ++i) {
    painter.setBrush(QColor::fromRgbF(1.0, 1.0, 1.0, std::clamp<float>(model.lane_line_probs[i], 0.0, 0.7)));
    painter.drawPolygon(model.lane_lines[i]);
  }

  // road edges
  for (int i = 0; i < std::size(model.road_edges); ++i) {
    painter.setBrush(QColor::fromRgbF(1.0, 0, 0, std::clamp<float>(1.0 - model.road_edge_stds[i], 0.0, 1.0)));
    painter.drawPolygon(model.road_edges[i]);
  }

  // the path, one filled area coloured by state (g_blinker ShowPathStatusColor, on; TiphTech c3
  // ShowPathColor 20, auto): no lead green, a lead held or slowing yellow, speeding up orange, off black
  const SubMaster &sm = *(uiState()->sm);
  QColor path_color = QColor(0, 255, 0, 120);  // engaged, no lead
  if (!show_path_status_color) {
    path_color = QColor::fromHslF(197 / 360., 1.0, 0.55, 0.7);  // g_blinker with the status colour off
  } else if (!uiState()->engaged()) {
    path_color = QColor(0, 0, 0, 120);
  } else {
    const auto lead = sm["radarState"].getRadarState().getLeadOne();
    const auto accels = sm["longitudinalPlan"].getLongitudinalPlan().getAccels();
    const float accel = accels.size() > 0 ? accels[0] : 0.0f;
    if (lead.getStatus()) {
      // no red on the path (slowing shows on the border's top half): slowing stays yellow
      if (accel >= 0.5f) path_color = QColor(255, 153, 0, 120);  // accelerating
      else               path_color = QColor(255, 255, 0, 120);  // steady or slowing
    }
  }
  painter.setRenderHint(QPainter::Antialiasing);
  painter.setBrush(path_color);
  painter.drawPolygon(model.track);

  drawTireTrack(painter, model);
  painter.restore();
}

// TiphTech c3 (drawLaneCenterIndicator, tyre trajectory): a band along each edge of the tyre track,
// a sixth of its width, full colour at the edge fading to nothing inward. Green; the side the car leans to goes
// green -> yellow -> red with how close it is to the line, and from 0.5 m off the centre it blinks red / orange.
void GlbHudRenderer::drawTireTrack(QPainter &p, const GlbModelData &model) {
  const QPolygonF &tire = model.tire;
  const int count = tire.size();
  const int half = count / 2;
  if (half < 2 || count % 2 != 0) return;

  const float offset = model.lane_valid ? model.lane_offset_m : 0.0f;
  const float danger = model.lane_valid ? model.lane_danger : 0.0f;
  auto grad_color = [](float d) {
    float r = 0.0f, g = 180.0f;
    if (d <= 0.10f) {
    } else if (d <= 0.60f) {
      r = (d - 0.10f) / 0.50f * 255.0f;
    } else if (d <= 1.00f) {
      r = 255.0f;
      g = 180.0f - (d - 0.60f) / 0.40f * 180.0f;
    } else {
      r = 255.0f;
      g = 0.0f;
    }
    return QColor((int)r, (int)g, 0, 255);
  };
  const QColor green(0, 200, 0, 255);
  QColor color_left = green, color_right = green;
  if (std::abs(offset) >= 0.5f) {
    const bool pulse = (static_cast<uint64_t>(millis_since_boot()) % 800) < 400;
    const QColor side = pulse ? QColor(255, 0, 0, 255) : QColor(255, 100, 0, 200);
    if (offset > 0.0f) color_left = side; else color_right = side;
  } else if (offset > 0.02f) {
    color_left = grad_color(danger);
  } else if (offset < -0.02f) {
    color_right = grad_color(danger);
  }

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(Qt::NoPen);
  auto band = [&](bool is_left, const QColor &color) {
    QColor clear = color;
    clear.setAlpha(0);
    for (int i = 0; i + 1 < half; ++i) {
      // near -> far pairs: left = tire[half + i], right = tire[half - 1 - i]
      const QPointF l0 = tire[half + i], r0 = tire[half - 1 - i];
      const QPointF l1 = tire[half + i + 1], r1 = tire[half - 2 - i];
      const QPointF o0 = is_left ? l0 : r0, o1 = is_left ? l1 : r1;  // the outer edge
      const QPointF c0 = is_left ? r0 : l0, c1 = is_left ? r1 : l1;  // the other edge
      // pieces about 5 px tall, each with its own gradient across the band
      const int pieces = std::max(1, (int)(std::abs(o1.y() - o0.y()) / 5.0));
      for (int k = 0; k < pieces; ++k) {
        const qreal t0 = (qreal)k / pieces, t1 = (qreal)(k + 1) / pieces;
        const QPointF oa = o0 + (o1 - o0) * t0, ob = o0 + (o1 - o0) * t1;
        const QPointF ca = c0 + (c1 - c0) * t0, cb = c0 + (c1 - c0) * t1;
        const QPointF ia = oa + (ca - oa) / 6.0, ib = ob + (cb - ob) / 6.0;
        const QPointF edge = ob - oa;
        const qreal len = std::hypot(edge.x(), edge.y());
        if (len < 0.5) continue;
        const QPointF mid = (oa + ob) / 2.0;
        // across the edge, towards the inside, as wide as the band
        QPointF normal(edge.y() / len, -edge.x() / len);
        const QPointF inward = (ia + ib) / 2.0 - mid;
        if (normal.x() * inward.x() + normal.y() * inward.y() < 0) normal = -normal;
        const qreal width = std::max<qreal>(1.0, normal.x() * inward.x() + normal.y() * inward.y());
        QLinearGradient g(mid, mid + normal * width);
        g.setColorAt(0.0, color);
        g.setColorAt(1.0, clear);
        p.setBrush(g);
        const QPointF quad[4] = {oa, ia, ib, ob};
        p.drawPolygon(quad, 4);
      }
    }
  };
  band(true, color_left);
  band(false, color_right);
  p.restore();
}

// lead frame width limits (a close lead does not cover the screen)
#define LEAD_BOX_MIN_W 180.0f
#define LEAD_BOX_MAX_W 320.0f

void GlbHudRenderer::drawLead(QPainter &p, const GlbModelData &model) {
  p.save();
  p.setRenderHint(QPainter::Antialiasing);

  const bool is_metric = uiState()->scene.is_metric;

  // the second lead's frame (behind, first)
  if (model.lead_status[1] && std::isfinite(model.lead_left[1].x()) && std::isfinite(model.lead_left[1].y()) &&
      std::isfinite(model.lead_right[1].x())) {
    const float xl = model.lead_left[1].x();
    const float xr = model.lead_right[1].x();
    const float ly = model.lead_left[1].y();
    const float w2 = std::clamp(xr - xl, 80.0f, LEAD_BOX_MAX_W * 0.8f);
    const QRect box2((int)(xl - 10), (int)(ly - w2 * 0.8f), (int)(w2 + 20), (int)(w2 * 0.8f));
    p.setPen(QPen(QColor(218, 111, 37, 255), 2));
    p.setBrush(QColor(0, 0, 0, 10));
    p.drawRoundedRect(box2, 15, 15);
  }

  const bool lead_one_shown = model.lead_status[0] && std::isfinite(model.lead_left[0].x()) &&
                              std::isfinite(model.lead_left[0].y()) && std::isfinite(model.lead_right[0].x());
  if (lead_one_shown) {
    const float xl = model.lead_left[0].x();
    const float xr = model.lead_right[0].x();
    float ly = model.lead_left[0].y();
    // a close lead's projected width explodes: cap it, and smooth it over frames
    const float w_raw = std::clamp(xr - xl, LEAD_BOX_MIN_W, LEAD_BOX_MAX_W);
    const float cx_raw = std::clamp((xl + xr) / 2.0f, 200.0f, (float)width() - 200.0f);
    const float cy_raw = std::clamp(ly, 150.0f, (float)height() - 120.0f);

    const float a = 0.85f;
    if (lead_box_w <= 0.0f) { lead_box_w = w_raw; lead_box_x = cx_raw; lead_box_y = cy_raw; }
    lead_box_w = lead_box_w * a + w_raw * (1.0f - a);
    lead_box_x = lead_box_x * a + cx_raw * (1.0f - a);
    lead_box_y = lead_box_y * a + cy_raw * (1.0f - a);

    const float w1 = lead_box_w;
    const float cx = lead_box_x;
    ly = lead_box_y;

    // orange when the radar has the lead, blue when only the model
    const QColor stroke = model.lead_radar[0] ? QColor(255, 175, 3, 255) : QColor(0, 0, 255, 255);
    const QRect box((int)(cx - w1 / 2 - 10), (int)(ly - w1 * 0.8f), (int)(w1 + 20), (int)(w1 * 0.8f));
    p.setPen(QPen(stroke, 3));
    p.setBrush(QColor(0, 0, 0, 10));
    p.drawRoundedRect(box, 15, 15);
  }

  // the distance to the lead in white right of its frame, on its bottom line (on request, in place of the lead's speed):
  // the radar's, else the model's
  if (lead_one_shown) {
    const SubMaster &sm = *(uiState()->sm);
    const auto lead = sm["radarState"].getRadarState().getLeadOne();
    if (lead.getStatus()) {
      const float dist = lead.getDRel() * (is_metric ? 1.0f : 3.28084f);
      const QString text = QString::number(dist, 'f', dist < 100.0f ? 1 : 0) + (is_metric ? " m" : " ft");
      const float w1 = lead_box_w;
      const int right = qRound(lead_box_x + w1 / 2 + 10);
      glbFont(p, 40, "Bold");
      const int tx = right + 12, ty = qRound(lead_box_y) - 2;  // the frame's bottom is lead_box_y
      p.setPen(QColor(0, 0, 0, 160));
      p.drawText(tx + 2, ty + 2, text);
      p.setPen(CT_WHITE);
      p.drawText(tx, ty, text);
    }
  }

  if (!lead_one_shown) lead_box_w = 0.0f;  // the lead is gone: start the EMA over

  p.restore();
}

// g_blinker read the phone nav app's state from its own file; here s20navid's guide file, the same streams
// (guidance_current / guidance_next / vehicle / route / speed, updated_at_ms, stream_updated_at_ms)
void GlbHudRenderer::updateNavi() {
  const uint64_t now = millis_since_boot();
  if (navi_last_read != 0 && now - navi_last_read < 500) return;
  navi_last_read = now;

  QFile file("/dev/shm/s20navi_guide.json");
  if (!file.open(QIODevice::ReadOnly)) {
    navi_updated_at = navi_guidance_updated_at = 0;
    return;
  }
  QJsonParseError error;
  const QJsonDocument doc = QJsonDocument::fromJson(file.readAll(), &error);
  if (error.error != QJsonParseError::NoError || !doc.isObject()) return;

  const QJsonObject root = doc.object();
  navi_updated_at = root.value("updated_at_ms").toVariant().toULongLong();
  const QJsonObject stream_times = root.value("stream_updated_at_ms").toObject();
  navi_guidance_updated_at = stream_times.contains("guidance_current")
    ? stream_times.value("guidance_current").toVariant().toULongLong()
    : navi_updated_at;
  const QJsonObject vehicle = root.value("vehicle").toObject();
  navi_road = vehicle.value("road_name").toString();

  const QJsonObject guide = root.value("guidance_current").toObject();
  navi_instruction = guide.value("main_text").toString();
  if (navi_instruction.isEmpty()) navi_instruction = guide.value("road_name").toString();
  navi_distance = guide.contains("distance_m") ? guide.value("distance_m").toInt() : -1;
  navi_turn_type = guide.value("turn_type").toInt();

  const QJsonObject next_guide = root.value("guidance_next").toObject();
  navi_next_instruction = next_guide.value("main_text").toString();
  if (navi_next_instruction.isEmpty()) navi_next_instruction = next_guide.value("road_name").toString();

  const QJsonObject route = root.value("route").toObject();
  navi_remain_distance = route.contains("remain_distance_m") ? route.value("remain_distance_m").toInt() : -1;
  navi_remain_time = route.contains("remain_time_sec") ? route.value("remain_time_sec").toInt() : -1;

  // the speed stream: the road's limit and the safety (SDI) notice
  navi_speed_limit = 0;
  navi_safety_description.clear();
  const QJsonObject speed = root.value("speed").toObject();
  if (!speed.isEmpty()) {
    static const char *limit_keys[] = {
      "road_limit_kph", "limit_speed", "roadLimitKph",
      "section_speed_limit_kph", "sectionSpeedLimitKph",
      "sdi_speed_limit_kph", "sdiSpeedLimitKph"
    };
    for (const char *k : limit_keys) {
      if (speed.contains(k)) {
        const int v = speed.value(k).toInt();
        if (v > 0 && v <= 150) { navi_speed_limit = v; break; }
      }
    }
    static const char *description_keys[] = {
      "sdi_description", "sdiDescription", "sdi_descr", "sdiDescr",
      "safety_description", "safetyDescription",
      "camera_description", "cameraDescription", "description"
    };
    for (const char *k : description_keys) {
      if (speed.contains(k)) {
        const QString value = speed.value(k).toString().trimmed();
        if (!value.isEmpty()) { navi_safety_description = value; break; }
      }
    }
  }
}

// bottom right: instruction, turn card (picture + distance), ETA and distance left, road name or safety notice.
// g_blinker's MAP mode (drawNaviMap) adds the nav app's map above it near a turn, or always with ShowRouteMapAlways.
void GlbHudRenderer::drawNaviPanel(QPainter &p) {
  const qint64 wall_now = QDateTime::currentMSecsSinceEpoch();
  const bool navi_fresh = navi_updated_at != 0 &&
                          wall_now - static_cast<qint64>(navi_updated_at) >= -5000 &&
                          wall_now - static_cast<qint64>(navi_updated_at) <= 35000;
  const qint64 guidance_age = wall_now - static_cast<qint64>(navi_guidance_updated_at);
  const bool navigation_fresh = navi_guidance_updated_at != 0 && guidance_age >= -5000 && guidance_age <= 3000;
  // right after a new destination some nav builds send remain_distance_m 0 or none for a while but keep guiding:
  // fresh, meaningful guidance counts as a route too (the app's empty default guidance does not)
  const bool guidance_present = navi_distance > 0 || navi_turn_type > 0 || !navi_instruction.trimmed().isEmpty();
  const bool route_active = navi_remain_distance > 0 || (navigation_fresh && guidance_present);
  if (!show_navi_panel || !navi_fresh || !route_active) {
    resetNaviMap();
    return;
  }

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);

  const qreal ui_scale = std::min(width() / 1920.0, height() / 1080.0);
  const int right_margin = qRound(10 * ui_scale);
  const int bottom_margin = qRound(5 * ui_scale);
  const int panel_w = qRound(500 * ui_scale);
  const int compact_h = qRound(320 * ui_scale);
  const QRect compact_box(width() - right_margin - panel_w, height() - bottom_margin - compact_h, panel_w, compact_h);

  int navigation_direction = 0;
  const NavigationKind navigation_kind = navigationKind(navi_turn_type, navi_instruction, &navigation_direction);
  const bool navigation_available = noo_enabled && navigation_fresh && navi_distance >= 0 &&
                                    navigation_kind != NavigationKind::NONE;

  p.setPen(QPen(QColor(255, 255, 255, 220), std::max(1, qRound(2 * ui_scale))));
  p.setBrush(QColor(0, 0, 0, 150));
  p.drawRoundedRect(compact_box, qRound(30 * ui_scale), qRound(30 * ui_scale));

  QString title = navi_instruction;
  if (title.isEmpty()) title = navi_road;
  if (title.isEmpty()) title = QString::fromUtf8("경로 안내");
  glbFont(p, std::max(18, qRound(30 * ui_scale)), "Bold");
  p.setPen(Qt::white);
  p.drawText(QRect(compact_box.x() + qRound(14 * ui_scale), compact_box.y() + qRound(4 * ui_scale),
                   compact_box.width() - qRound(28 * ui_scale), qRound(52 * ui_scale)),
             Qt::AlignLeft | Qt::AlignVCenter,
             QFontMetrics(p.font()).elidedText(title, Qt::ElideRight, compact_box.width() - qRound(28 * ui_scale)));

  // NOO state badge (right of the title), from s20Noo (g_blinker: lateralPlan.noo*):
  //   turn steering: blue  TURN ◀ / TURN ▶;  lane change: green  2▶3;  planned: teal  2>3;  none: grey  c4/m3
  const SubMaster &sm = *(uiState()->sm);
  if (sm.alive("s20Noo")) {
    const auto noo = sm["s20Noo"].getS20Noo();
    const int noo_turn = noo.getNooTurnDirection();
    const int noo_cur = noo.getNooCurrentLane();
    const int noo_tgt = noo.getNooTargetLane();
    const int noo_lc = noo.getNooLaneChangeDirection();
    const int noo_cam = noo.getNooCameraLaneCount();
    const int noo_map = noo.getNooRouteLaneCount();

    QString noo_str;
    QColor noo_color;
    if (noo_turn != 0) {
      noo_str = noo_turn < 0 ? QString::fromUtf8("TURN ◀") : QString::fromUtf8("TURN ▶");
      noo_color = QColor(0, 90, 220, 220);
    } else if (noo_lc != 0 && noo_cur > 0 && noo_tgt > 0) {
      noo_str = QString("%1%2%3").arg(noo_cur)
                    .arg(noo_lc < 0 ? QString::fromUtf8("◀") : QString::fromUtf8("▶")).arg(noo_tgt);
      noo_color = QColor(0, 170, 60, 220);
    } else if (noo_cur > 0 && noo_tgt > 0) {
      noo_str = QString("%1>%2").arg(noo_cur).arg(noo_tgt);
      noo_color = QColor(0, 150, 160, 220);
    } else if (noo_cam > 0 || noo_map > 0) {
      noo_str = QString("c%1/m%2").arg(noo_cam).arg(noo_map);
      noo_color = QColor(96, 102, 110, 200);
    }

    if (!noo_str.isEmpty()) {
      glbFont(p, std::max(14, qRound(24 * ui_scale)), "Bold");
      const int pad = qRound(12 * ui_scale);
      const int badge_w = QFontMetrics(p.font()).horizontalAdvance(noo_str) + pad * 2;
      const int badge_h = qRound(38 * ui_scale);
      const QRect badge(compact_box.right() - qRound(14 * ui_scale) - badge_w,
                        compact_box.y() + qRound(10 * ui_scale), badge_w, badge_h);
      p.setPen(Qt::NoPen);
      p.setBrush(noo_color);
      p.drawRoundedRect(badge, qRound(10 * ui_scale), qRound(10 * ui_scale));
      p.setPen(Qt::white);
      p.drawText(badge, Qt::AlignCenter, noo_str);
    }
  }

  const int turn_center_x = compact_box.x() + qRound(70 * ui_scale);
  const int turn_center_y = compact_box.y() + qRound(166 * ui_scale);
  const QRect turn_card(turn_center_x - qRound(56 * ui_scale), turn_center_y - qRound(102 * ui_scale),
                        qRound(112 * ui_scale), qRound(245 * ui_scale));
  const bool navigation_prepare = navigation_available && navi_distance > 350;
  const bool navigation_apply = navigation_available && !navigation_prepare;
  const bool navigation_blink_on = !navigation_apply || blink_timer <= 8;
  p.setPen(QPen(QColor(255, 255, 255, 230), std::max(2, qRound(2 * ui_scale))));
  p.setBrush(QColor(55, 55, 55, 170));
  p.drawRoundedRect(turn_card, qRound(12 * ui_scale), qRound(12 * ui_scale));

  const int turn_icon_w = qRound(106 * ui_scale);
  const int turn_icon_h = qRound(158 * ui_scale);
  const QRect turn_icon(turn_center_x - turn_icon_w / 2, turn_center_y - qRound(84 * ui_scale), turn_icon_w, turn_icon_h);
  const QPixmap *turn_pixmap = nullptr;
  if (navigation_kind == NavigationKind::TURN) {
    turn_pixmap = navigation_direction < 0 ? &ic_turn_l : &ic_turn_r;
  } else if (navigation_kind == NavigationKind::FORK) {
    turn_pixmap = navigation_direction < 0 ? &ic_fork_l : &ic_fork_r;
  } else if (navigation_kind == NavigationKind::UTURN) {
    turn_pixmap = &ic_turn_u;
  }

  if (turn_pixmap != nullptr && !turn_pixmap->isNull()) {
    // the pictures as they are; while NOO acts on the turn they blink
    const QRect turn_source(48, 48, 160, 160);
    if (navigation_blink_on) p.drawPixmap(turn_icon, *turn_pixmap, turn_source);
  } else if (navigation_kind == NavigationKind::TURN || navigation_kind == NavigationKind::FORK ||
             navigation_kind == NavigationKind::UTURN) {
    if (navigation_blink_on) {
      drawTurnArrow(p, turn_icon, navi_turn_type, navi_instruction, Qt::white, std::max(6, qRound(13 * ui_scale)));
    }
  } else {
    glbFont(p, std::max(18, qRound(32 * ui_scale)), "Bold");
    p.setPen(Qt::white);
    QString fallback_text = QString::fromUtf8("안내");
    if (navigation_kind == NavigationKind::ROTARY) {
      fallback_text = QString::fromUtf8("감속:5");
    } else if (navi_turn_type > 0) {
      fallback_text = QString::fromUtf8("감속:%1").arg(navi_turn_type);
    }
    p.drawText(turn_icon, Qt::AlignCenter, fallback_text);
  }

  glbFont(p, std::max(18, qRound(30 * ui_scale)), "Bold");
  p.setPen(Qt::white);
  const QString turn_distance = naviDistanceText(navi_distance);
  p.drawText(QRect(turn_card.x(), turn_card.bottom() - qRound(52 * ui_scale), turn_card.width(), qRound(46 * ui_scale)),
             Qt::AlignCenter, turn_distance.isEmpty() ? QString("--") : turn_distance);

  const int info_x = compact_box.x() + qRound(136 * ui_scale);
  const int info_w = compact_box.right() - info_x - qRound(14 * ui_scale);
  const bool eta_valid = navi_remain_time > 0;
  const QDateTime eta = QDateTime::currentDateTime().addSecs(eta_valid ? navi_remain_time : 0);
  const int eta_hour = eta.time().hour();
  const QString ampm_text = eta_valid ? (eta_hour < 12 ? QString::fromUtf8("오전") : QString::fromUtf8("오후")) : QString();
  const QString time_text = eta_valid
      ? QString("%1:%2").arg(eta_hour % 12 == 0 ? 12 : eta_hour % 12).arg(eta.time().minute(), 2, 10, QChar('0'))
      : QString("--:--");
  const bool distance_in_km = navi_remain_distance >= 1000;
  const QString distance_text = navi_remain_distance < 0
      ? QString("--")
      : (distance_in_km ? QString::number(navi_remain_distance / 1000.0, 'f', 1) : QString::number(navi_remain_distance));
  const QString distance_unit = navi_remain_distance < 0 ? QString() : (distance_in_km ? QString("km") : QString("m"));

  // ETA and distance left on one baseline: time / distance full size, their labels and unit smaller
  const int full_size = std::max(26, qRound(42 * ui_scale));
  const int half_size = std::max(24, qRound(25 * ui_scale));
  const int quarter_size = std::max(18, qRound(18 * ui_scale));
  const int eta_baseline = compact_box.y() + qRound(126 * ui_scale);
  int eta_x = info_x;
  const auto draw_eta_part = [&](const QString &text, int font_size, int gap) {
    glbFont(p, font_size, "Bold");
    p.setPen(Qt::white);
    p.drawText(eta_x, eta_baseline, text);
    eta_x += QFontMetrics(p.font()).horizontalAdvance(text) + gap;
  };
  draw_eta_part(ampm_text, half_size, qRound(5 * ui_scale));
  draw_eta_part(time_text, full_size, qRound(4 * ui_scale));
  draw_eta_part(QString::fromUtf8("예정"), quarter_size, qRound(15 * ui_scale));
  draw_eta_part(distance_text, full_size, qRound(3 * ui_scale));
  draw_eta_part(distance_unit, half_size, 0);

  QString road_text = navi_safety_description;
  const bool has_safety_description = !road_text.isEmpty();
  if (road_text.isEmpty()) road_text = navi_road;
  if (road_text.isEmpty()) road_text = navi_next_instruction;
  glbFont(p, std::max(24, qRound(38 * ui_scale)), "Bold");
  const QRect road_box(info_x, compact_box.y() + qRound(230 * ui_scale), info_w, qRound(55 * ui_scale));
  const QString visible_road_text =
      QFontMetrics(p.font()).elidedText(road_text, Qt::ElideRight, info_w - qRound(13 * ui_scale));
  if (has_safety_description && !visible_road_text.isEmpty()) {
    const int pill_w = std::min(info_w, QFontMetrics(p.font()).horizontalAdvance(visible_road_text) + qRound(16 * ui_scale));
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 120, 55, 230));
    p.drawRoundedRect(QRect(road_box.x(), road_box.y() + qRound(4 * ui_scale), pill_w, road_box.height() - qRound(8 * ui_scale)),
                      qRound(10 * ui_scale), qRound(10 * ui_scale));
  }
  p.setPen(Qt::white);
  p.drawText(road_box.adjusted(qRound(6 * ui_scale), 0, 0, 0), Qt::AlignLeft | Qt::AlignVCenter, visible_road_text);

  // g_blinker (c3-wip AutoTurnMapChange): a turn or fork from 160-350 m by the road's speed, a U-turn from 1000 m
  const qreal map_speed = std::clamp<qreal>(navi_speed_limit > 0 ? navi_speed_limit : 50, 30.0, 100.0);
  qreal map_start_distance = map_speed <= 50.0 ? 160.0 + (map_speed - 30.0) * 2.0 : 200.0 + (map_speed - 50.0) * 3.0;
  if (navigation_kind == NavigationKind::UTURN) map_start_distance = 1000.0;
  const bool navigation_map_request = navigation_available && navi_distance <= map_start_distance;
  drawNaviMap(p, compact_box, ui_scale, show_map_image && (show_route_map_always || navigation_map_request), wall_now);

  p.restore();
}

void GlbHudRenderer::resetNaviMap() {
  map_mode = false;
  map_enter_since = 0;
  map_exit_since = 0;
  map_checked_at = 0;
}

// g_blinker onroad_navi.inc: MAP mode starts 0.2 s after it is asked for and ends 5 s after; the newest map picture
// (checked 5 times a second) is drawn only while it is at most 2.5 s old, cropped under the phone's status bar.
void GlbHudRenderer::drawNaviMap(QPainter &p, const QRect &compact_box, qreal ui_scale, bool map_request, qint64 wall_now) {
  if (!show_map_image) {
    resetNaviMap();
    return;
  }
  if (map_request) {
    map_exit_since = 0;
    if (map_enter_since == 0) map_enter_since = wall_now;
    if (wall_now - map_enter_since >= 200) map_mode = true;
  } else {
    map_enter_since = 0;
    if (map_mode) {
      if (map_exit_since == 0) map_exit_since = wall_now;
      if (wall_now - map_exit_since >= 5000) {
        map_mode = false;
        map_exit_since = 0;
      }
    } else {
      map_exit_since = 0;
    }
  }
  if (!map_mode) {
    map_checked_at = 0;
    return;
  }

  static const QString map_path = "/dev/shm/carrot_navi_map.jpg";
  const uint64_t map_now = millis_since_boot();
  if (map_checked_at == 0 || map_now - map_checked_at >= 200) {
    map_checked_at = map_now;
    const QFileInfo map_info(map_path);
    if (!map_info.exists() || !map_info.isFile() || map_info.size() <= 0) {
      map_pixmap = QPixmap();
      map_modified_at = 0;
    } else {
      const qint64 modified_at = map_info.lastModified().toMSecsSinceEpoch();
      if (map_pixmap.isNull() || modified_at != map_modified_at) {
        QPixmap candidate;
        if (candidate.load(map_path, "JPEG")) {
          map_pixmap = candidate;
          map_modified_at = modified_at;
        } else {
          map_pixmap = QPixmap();
          map_modified_at = 0;
        }
      }
    }
  }

  const qint64 map_age = wall_now - map_modified_at;
  if (map_pixmap.isNull() || map_age < 0 || map_age > 2500) return;

  // below the top status line (LT / SR), 10 px above the nav panel, as wide as it
  const int map_top = qRound(80 * ui_scale);
  const int map_h = compact_box.top() - qRound(10 * ui_scale) - map_top;
  if (map_h < 40) return;
  const QRect map_panel(compact_box.x(), map_top, compact_box.width(), map_h);
  const int radius = qRound(30 * ui_scale);

  if (map_scaled_modified_at != map_modified_at || map_scaled_size != map_panel.size()) {
    const qreal status_bar_h = std::min<qreal>(map_pixmap.height() / 8.0, map_pixmap.width() * 0.05);
    const QRectF content(0.0, status_bar_h, map_pixmap.width(), map_pixmap.height() - status_bar_h);
    const qreal target_aspect = static_cast<qreal>(map_panel.width()) / map_panel.height();
    qreal source_w = content.width();
    qreal source_h = content.height();
    if (source_w / source_h > target_aspect) {
      source_w = source_h * target_aspect;
    } else {
      source_h = source_w / target_aspect;
    }
    const QRectF source_rect(content.center().x() - source_w / 2.0, content.center().y() - source_h / 2.0,
                             source_w, source_h);
    const QPixmap scaled = map_pixmap.copy(source_rect.toRect()).scaled(map_panel.size(), Qt::IgnoreAspectRatio,
                                                                        Qt::SmoothTransformation);
    QImage rounded(map_panel.size(), QImage::Format_ARGB32_Premultiplied);
    rounded.fill(Qt::transparent);
    QPainter map_painter(&rounded);
    map_painter.setRenderHint(QPainter::Antialiasing);
    QPainterPath clip;
    clip.addRoundedRect(QRectF(QPointF(0, 0), map_panel.size()), radius, radius);
    map_painter.setClipPath(clip);
    map_painter.drawPixmap(0, 0, scaled);
    map_painter.end();
    map_scaled = rounded;
    map_scaled_modified_at = map_modified_at;
    map_scaled_size = map_panel.size();
  }

  p.setPen(QPen(QColor(255, 255, 255, 220), std::max(1, qRound(2 * ui_scale))));
  p.setBrush(QColor(0, 0, 0, 150));
  p.drawRoundedRect(map_panel, radius, radius);
  p.drawImage(map_panel.topLeft(), map_scaled);
}

// GC pilot: the left panel (the renewed driving screen): one see-through box with a white frame, as wide as
// g_blinker's info box (475 px). Top down: address and CPU / GPU load; date, time and the SCC bus; gear, speed, set
// speed (g_blinker's green arc over it), the speed applied now and why, the road's limit; a line; the speed camera /
// section sign or the bump picture; at the bottom the tyre pressures around the car (a tap there records the screen),
// the cruise gap bars and the gear, and the CPU / GPU temperatures with the driving personality.
namespace {

void textAt(QPainter &p, int x, int baseline, const QString &text, int size, const char *style, const QColor &color,
            Qt::Alignment align = Qt::AlignLeft, bool shadow = false) {
  if (text.isEmpty()) return;
  glbFont(p, size, style);
  const int w = QFontMetrics(p.font()).horizontalAdvance(text);
  int left = x;
  if (align & Qt::AlignRight) left = x - w;
  else if (align & Qt::AlignHCenter) left = x - w / 2;
  if (shadow) {
    p.setPen(blackA(200));
    p.drawText(left + 3, baseline + 4, text);
  }
  p.setPen(color);
  p.drawText(left, baseline, text);
}

int textWidth(const QString &text, int size, const char *style) {
  return QFontMetrics(glbFontOf(size, style)).horizontalAdvance(text);
}

// on request the left panel's neon look (from the speed's): a cyan glow, frames and lines in light cyan
const QColor NEON_CYAN(0, 200, 255);
const QColor NEON_FRAME(120, 220, 255, 220);

// the text in a white-to-tint gradient over a glow in `glow` (three soft strokes of its outline, wider for bigger text)
void neonText(QPainter &p, int x, int baseline, const QString &text, int size, const char *style, const QColor &glow,
              Qt::Alignment align = Qt::AlignLeft, const QColor &tint = QColor(190, 240, 255)) {
  if (text.isEmpty()) return;
  const QFont f = glbFontOf(size, style);
  const int w = QFontMetrics(f).horizontalAdvance(text);
  int left = x;
  if (align & Qt::AlignRight) left = x - w;
  else if (align & Qt::AlignHCenter) left = x - w / 2;
  QPainterPath path;
  path.addText(QPointF(left, baseline), f, text);
  const qreal k = std::max(0.35, size / 150.0);
  p.save();
  p.setBrush(Qt::NoBrush);
  const std::pair<qreal, int> layers[] = {{26, 40}, {16, 70}, {8, 120}};
  for (const auto &[width, alpha] : layers) {
    QColor gc = glow;
    gc.setAlpha(alpha);
    p.setPen(QPen(gc, width * k, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    p.drawPath(path);
  }
  QLinearGradient lg(0, baseline - size * 0.75, 0, baseline);
  lg.setColorAt(0, QColor(255, 255, 255));
  lg.setColorAt(1, tint);
  p.setPen(Qt::NoPen);
  p.setBrush(lg);
  p.drawPath(path);
  p.restore();
}

// a frame with a soft glow under a thin bright line
void neonRect(QPainter &p, const QRectF &r, qreal radius, const QColor &col, qreal width, const QBrush &fill = Qt::NoBrush) {
  p.save();
  if (fill.style() != Qt::NoBrush) {
    p.setPen(Qt::NoPen);
    p.setBrush(fill);
    p.drawRoundedRect(r, radius, radius);
  }
  p.setBrush(Qt::NoBrush);
  const std::pair<qreal, int> layers[] = {{width + 12, 28}, {width + 6, 55}};
  for (const auto &[w, alpha] : layers) {
    QColor gc = col;
    gc.setAlpha(alpha);
    p.setPen(QPen(gc, w));
    p.drawRoundedRect(r, radius, radius);
  }
  p.setPen(QPen(col, width));
  p.drawRoundedRect(r, radius, radius);
  p.restore();
}

// a line that fades out to the right
void glowLine(QPainter &p, qreal x, qreal y, qreal w, const QColor &col, qreal h = 6) {
  QLinearGradient ul(x, 0, x + w, 0);
  QColor c0 = col, c1 = col;
  c0.setAlpha(230);
  c1.setAlpha(0);
  ul.setColorAt(0, c0);
  ul.setColorAt(1, c1);
  p.save();
  p.setPen(Qt::NoPen);
  p.setBrush(ul);
  p.drawRoundedRect(QRectF(x, y - h / 2, w, h), h / 2, h / 2);
  p.restore();
}

// a rounded chip with its text, a faint glow of its colour around it
void neonPill(QPainter &p, const QRectF &r, const QColor &fill, const QString &text, int size) {
  p.save();
  QColor halo = fill;
  halo.setAlpha(60);
  p.setPen(QPen(halo, 8));
  p.setBrush(fill);
  p.drawRoundedRect(r, r.height() / 2, r.height() / 2);
  glbFont(p, size, "ExtraBold");
  p.setPen(CT_WHITE);
  p.drawText(r, Qt::AlignCenter, text);
  p.restore();
}

QString readPowerSupply(const char *file) {
  QFile f(QString("/sys/class/power_supply/") + file);
  return f.open(QIODevice::ReadOnly) ? QString::fromUtf8(f.readAll()).trimmed() : QString();
}

// the phone's battery voltage and current, read once a second ("4.19V", "+0.52A"; + and charging while it charges)
struct BatteryText { QString volt, amp; bool charging = false; };

const BatteryText &batteryText() {
  static BatteryText b;
  static uint64_t read_at = 0;
  const uint64_t now = millis_since_boot();
  if (read_at != 0 && now - read_at < 1000) return b;
  read_at = now;
  b = BatteryText();
  if (readPowerSupply("battery/present") == "0") return b;
  bool ok = false;
  const double v = readPowerSupply("battery/voltage_now").toDouble(&ok);
  if (ok && v > 0) b.volt = QString::number(v > 100000 ? v / 1e6 : (v > 1000 ? v / 1e3 : v), 'f', 2) + "V";
  // current_avg is mA (+ charging); uA on kernels that report it so
  const double c = readPowerSupply("battery/current_avg").toDouble(&ok);
  if (ok) {
    const double a = std::abs(c) > 20000 ? c / 1e6 : c / 1e3;
    b.amp = QString("%1%2A").arg(a > 0.005 ? "+" : "").arg(a, 0, 'f', 2);
    b.charging = a > 0.005;
  }
  return b;
}

QRect record_button_rect;  // the car between the tyre pressures, in the camera view's pixels

}  // namespace

QRect GlbHudRenderer::recordButtonRect() { return record_button_rect; }

void GlbHudRenderer::drawMainHud(QPainter &p) {
  if (!show_left_hud) {  // g_blinker LEFT HUD PANEL off
    record_button_rect = QRect();
    return;
  }
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);
  p.setOpacity(1.0);

  UIState *s = uiState();
  const SubMaster &sm = *(s->sm);
  const auto car_state = sm["carState"].getCarState();
  const auto ex_state = car_state.getExState();
  const auto device_state = sm["deviceState"].getDeviceState();

  const bool is_metric = s->scene.is_metric;
  const float ms_to_disp = is_metric ? MS_TO_KPH : MS_TO_MPH;
  const float kph_to_disp = is_metric ? 1.0f : KM_TO_MILE;

  // the panel's area (the rows below are laid out in it); on request two boxes: the top one from the Wi-Fi row to under
  // the speeds (row_top + 146 is the speed's baseline), the bottom one from above the tyre pressures / gap picture down
  // (bottom_base - 72 - 144 + 14 is the picture's top); the speed camera sign between them has no box
  const QRect panel(20, 20, 476, height() - 36);
  // on request the speed camera sign is on top and the speed box under it (top_y: the speed box's top)
  const int top_y = panel.y() + 300;
  const QRect top_box(panel.x(), top_y, panel.width(), (228 + 146 + 34));
  const QRect bottom_box(panel.x(), panel.bottom() - 28 - 222, panel.width(), 28 + 222 + 1);
  p.setPen(QPen(whiteA(217), 3));  // the boxes keep their white frames (on request), the rest is neon
  p.setBrush(blackA(70));  // on request a light shade behind the text (140 was too dark)
  p.drawRoundedRect(top_box, 36, 36);
  p.drawRoundedRect(bottom_box, 36, 36);

  const int x0 = panel.x() + 26;       // the content's left edge
  const int x1 = panel.right() - 26;   // and right edge

  // address (the phone's on the car's network) and the SCC bus on the right
  {
    const int base = top_y + 64;
    QString ip = deviceAddress();
    if (ip.isEmpty()) ip = "--";
    // the Wi-Fi mark
    p.save();
    p.setPen(QPen(NEON_CYAN, 4.2, Qt::SolidLine, Qt::RoundCap));
    p.setBrush(Qt::NoBrush);
    const QPointF c(x0 + 16, base - 2);
    for (int r : {24, 16, 8}) p.drawArc(QRectF(c.x() - r, c.y() - r, r * 2, r * 2), 45 * 16, 90 * 16);
    p.setPen(Qt::NoPen);
    p.setBrush(NEON_CYAN);
    p.drawEllipse(c, 3.2, 3.2);
    p.restore();
    textAt(p, x0 + 42, base, ip, 32, "Bold", CT_WHITE, Qt::AlignLeft, true);

    const int scc_bus = (int)sm["carParams"].getCarParams().getSccBus();
    const QString scc = QString("SCC ") + (scc_bus < 0 ? QString("none") : QString::number(scc_bus));
    const QColor scc_color(127, 211, 154, 255);
    textAt(p, x1, base, scc, 32, "Bold", scc_color, Qt::AlignRight, true);
    const QPointF dot(x1 - textWidth(scc, 32, "Bold") - 16, base - 11);
    QRadialGradient halo(dot, 18);
    halo.setColorAt(0, QColor(127, 211, 154, 160));
    halo.setColorAt(1, QColor(127, 211, 154, 0));
    p.setPen(Qt::NoPen);
    p.setBrush(halo);
    p.drawEllipse(dot, 18, 18);
    p.setBrush(scc_color);
    p.drawEllipse(dot, 8, 8);
  }

  // date (weekday) and the time
  {
    const int base = top_y + 128;
    const QDateTime now = QDateTime::currentDateTime();
    static const char *weekdays_ko[] = {"일", "월", "화", "수", "목", "금", "토"};
    const int wday = now.date().dayOfWeek() % 7;  // Qt: 1 Mon ... 7 Sun -> 0 Sun ... 6 Sat
    const QString date_str = now.toString("MM-dd") + " (" + QString::fromUtf8(weekdays_ko[wday]) + ")";
    textAt(p, x0, base, date_str, 38, "Bold", CT_WHITE, Qt::AlignLeft, true);
    neonText(p, x0 + textWidth(date_str, 38, "Bold") + 30, base, now.toString("HH:mm"), 38, "Bold", NEON_CYAN);
    // the line under the clock row (none under the speeds)
    glowLine(p, x0, base + 26, x1 - x0, NEON_CYAN, 4);
  }

  // the gear (for its box at the bottom), then the speed, the set speed, E2E / ACC and the speed applied now
  bool gear_changed = false;
  {
    // gear: P R N and the gear step in D (g_blinker), the one in use white
    QString gear_str = "M";
    switch (car_state.getGearShifter()) {
      case cereal::CarState::GearShifter::UNKNOWN: gear_str = "U"; break;
      case cereal::CarState::GearShifter::PARK:    gear_str = "P"; break;
      case cereal::CarState::GearShifter::DRIVE:  // g_blinker: the gear step in D
        gear_str = ex_state.getGearStep() > 0 ? QString::number(ex_state.getGearStep()) : "D";
        break;
      case cereal::CarState::GearShifter::NEUTRAL: gear_str = "N"; break;
      case cereal::CarState::GearShifter::REVERSE: gear_str = "R"; break;
      case cereal::CarState::GearShifter::SPORT:   gear_str = "S"; break;
      case cereal::CarState::GearShifter::LOW:     gear_str = "L"; break;
      case cereal::CarState::GearShifter::BRAKE:   gear_str = "B"; break;
      case cereal::CarState::GearShifter::ECO:     gear_str = "E"; break;
      default: gear_str = "M"; break;
    }
    // the gear column is left out on request: the gear is in its box by the gap bars, a new gear pops up into it
    // (ShowGearAnimation, below)
    gear_changed = !gear_str_last.isEmpty() && gear_str_last != gear_str;
    gear_str_last = gear_str;
  }

  // on request in neon: the speed glowing in the colour of what the car does (green speeding up, red slowing down,
  // cyan steady) with a line under it; on the right the set speed in a green capsule, under it what sets the speed
  // (ACC blue, E2E purple, OFF grey) and over it the speed applied now and why (the curve's: "커브 65")
  {
    const int area_top = top_y + 168;
    const float v_ego_disp = std::max(0.0f, (float)car_state.getVEgoCluster()) * ms_to_disp;
    const QString speed_str = QString::number((int)(v_ego_disp + 0.5f));
    const float a_ego = car_state.getAEgo();
    const QColor glow = a_ego > 0.25f ? QColor(60, 220, 120) : a_ego < -0.35f ? QColor(255, 70, 70) : NEON_CYAN;
    neonText(p, x0 + 6, area_top + 160, speed_str, speed_str.size() >= 3 ? 120 : 150, "SemiBold", glow);
    glowLine(p, x0, area_top + 184, 240, glow, 8);

    // set speed (g_blinker: sccSmoother.cruiseMaxSpeed while openpilot is engaged; here carState.exState.cruiseMaxSpeed,
    // vCruiseCluster when the car port leaves it 0, and selfdriveState.enabled)
    float cruise_max = ex_state.getCruiseMaxSpeed();
    if (cruise_max <= 0.f) cruise_max = car_state.getVCruiseCluster();
    const bool is_cruise_set = s->engaged() && cruise_max >= 10.0f && cruise_max < 255.0f;
    const QString cruise_str = is_cruise_set ? QString::number((int)(cruise_max * kph_to_disp + 0.5f)) : QString("--");
    const QRectF capsule(x1 - 150, area_top + 64, 150, 104);
    p.setPen(QPen(whiteA(217), 3));  // the set speed, gap and gear boxes in white (on request)
    p.setBrush(whiteA(25));
    p.drawRoundedRect(capsule, 26, 26);
    textAt(p, (int)capsule.center().x(), (int)capsule.top() + 30, "SET", 22, "Bold", QColor(120, 255, 120), Qt::AlignHCenter);
    textAt(p, (int)capsule.center().x(), (int)capsule.bottom() - 14, cruise_str, 62, "Bold", CT_WHITE, Qt::AlignHCenter, true);

    // what sets the speed now (longitudinalPlan.longitudinalPlanSource while openpilot does the speed): E2E when the
    // driving model's plan, else ACC; OFF when openpilot does not
    const bool long_active = sm["carControl"].getCarControl().getLongActive();
    const bool e2e = sm["longitudinalPlan"].getLongitudinalPlan().getLongitudinalPlanSource() ==
                     cereal::LongitudinalPlan::LongitudinalPlanSource::E2E;
    const QString mode = !long_active ? QString("OFF") : e2e ? QString("E2E") : QString("ACC");
    const QColor mode_color = !long_active ? QColor(110, 110, 110) : e2e ? QColor(156, 89, 255) : QColor(30, 144, 255);
    neonPill(p, QRectF(capsule.left(), capsule.bottom() + 12, capsule.width(), 42), mode_color, mode, 26);

    // the speed applied now and why (g_blinker sccSmoother.applyMaxSpeed / applySource): the nav limiter's
    // apply_kph / apply_source, else carState.exState.applyMaxSpeed when it differs from the set speed
    float show_speed = 0.0f;  // kph
    QString apply_source;
    const NaviCtrl ctrl = readNaviCtrl();
    if (is_cruise_set && ctrl.fresh && ctrl.apply_kph > 0 && !ctrl.apply_source.isEmpty() &&
        std::abs(ctrl.apply_kph - cruise_max) > 0.5f) {
      show_speed = ctrl.apply_kph;
      apply_source = ctrl.apply_source;
    } else {
      // GC pilot: the planner's vision curve speed sets the speed: "curve" and the curve's speed
      const float curve_kph = sm["longitudinalPlan"].getLongitudinalPlan().getCurveSpeedKph();
      const float apply_max = ex_state.getApplyMaxSpeed();
      if (is_cruise_set && curve_kph > 0.5f && curve_kph < cruise_max - 0.5f) {
        show_speed = curve_kph;
        apply_source = "curve";
      } else if (is_cruise_set && apply_max > 0 && std::abs(apply_max - cruise_max) > 0.5f) {
        show_speed = apply_max;
        // stock longitudinal: the phone ROM's curve speed (speed_controller) lowers the max speed
        if (ex_state.getCurveLimited()) apply_source = "curve";
      }
    }
    if (show_speed > 0.0f) {
      const QString name = apply_source == "curve" ? QString::fromUtf8("커브") : apply_source;
      const QString value = QString::number((int)(show_speed * kph_to_disp + 0.5f));
      neonPill(p, QRectF(capsule.left(), area_top + 6, capsule.width(), 46), QColor(218, 111, 37, 235),  // ochre
               name.isEmpty() ? value : name + " " + value, 28);
    }
  }

  // the speed camera / section sign or the bump picture: on request on top, over the speed box
  // on request a little over the top box (just above where its distance line was), the distance right of it
  drawSpeedLimit(p, QPoint(x0, top_y - 46 - 154));

  // bottom line: CPU / GPU temperatures and the driving personality (on request, no load)
  const int bottom_base = panel.bottom() - 22;
  {
    float cpu_temp = 0.f;
    const auto cpu_temp_c = device_state.getCpuTempC();
    if (std::size(cpu_temp_c) > 0) {
      for (int i = 0; i < (int)std::size(cpu_temp_c); ++i) cpu_temp += cpu_temp_c[i];
      cpu_temp /= (float)std::size(cpu_temp_c);
    }
    float gpu_temp = 0.f;
    for (float t : device_state.getGpuTempC()) gpu_temp = std::max(gpu_temp, t);

    const QColor hot = (blink_timer <= 8) ? QColor(255, 60, 60) : CT_WHITE;
    // "CPU 41°  GPU 43°" left, the drive mode in a small box on the right (on request, in place of the battery's voltage and current)
    const int fs = 32;  // on request, bigger and white so it reads at a glance
    const QString cpu_t = QString::number((int)std::round(cpu_temp)) + QString::fromUtf8("°");
    const QString gpu_t = gpu_temp > 0.f ? QString::number((int)std::round(gpu_temp)) + QString::fromUtf8("°") : QString("--");
    int tx = x0;
    auto labeled = [&](const QString &name, const QString &value, const QColor &color) {
      textAt(p, tx, bottom_base, name, fs, "SemiBold", whiteA(230));
      tx += textWidth(name, fs, "SemiBold");
      textAt(p, tx, bottom_base, value, fs, "Bold", color);
      tx += textWidth(value, fs, "Bold") + 20;
    };
    labeled("CPU ", cpu_t, cpu_temp > 80 ? hot : CT_WHITE);
    labeled("GPU ", gpu_t, gpu_temp > 80 ? hot : CT_WHITE);

    // the drive mode (Settings: MyDrivingMode, with drive mode auto as the planner applies it), colours as the
    // reference cluster: eco green, safe orange, normal grey, high red
    static const char *mode_names[] = {"연비", "안전", "보통", "고속"};
    int mode = sm["longitudinalPlan"].getLongitudinalPlan().getMyDrivingMode();
    if (mode < 1 || mode > 4) mode = 3;  // none yet: normal
    const QString name = QString::fromUtf8(mode_names[mode - 1]);
    const int box_w = textWidth(name, fs, "Bold") + 22, box_h = 46;
    const QRectF pbox(x1 - box_w, bottom_base - 36, box_w, box_h);
    // the HUD app's mode box has the same colours (s20/hud/remote_hud.py DRIVE_MODE_HUD)
    static const QColor mode_colors[] = {QColor(0, 160, 0, 220), QColor(235, 140, 0, 220),
                                         QColor(130, 130, 130, 220), QColor(201, 34, 49, 220)};
    neonPill(p, pbox.adjusted(-6, 0, 0, 0), mode_colors[mode - 1], name, fs - 2);  // neon chip (on request)
    glowLine(p, x0, bottom_base - 50, x1 - x0, NEON_CYAN, 3);
  }

  // tyre pressures around the car (g_blinker carState.tpms; here carState.exState.tpms), psi; the car records the
  // screen when tapped and blinks red while it records. Right of it the cruise gap bars
  {
    const int row_bottom = bottom_base - 78;  // the row stays where it was (panel bottom - 100)
    const int car_w = 56, car_h = 100;
    const int cy = row_bottom - car_h / 2;
    const int half_w = (x1 - x0) / 2;
    const int cx = x0 + half_w / 2;
    const QRect car(cx - car_w / 2, row_bottom - car_h, car_w, car_h);
    record_button_rect = QRect(x0 - 10, car.top() - 24, half_w + 20, car_h + 48);

    const auto tpms = ex_state.getTpms();
    const std::array<float, 4> pressures = {tpms.getFl(), tpms.getFr(), tpms.getRl(), tpms.getRr()};
    auto pressure = [&](int i) {
      const QString t = tpmsText(pressures[i]);
      return t.isEmpty() ? QString("--") : t;
    };
    const int lx = car.left() - 14, rx = car.right() + 14;
    // the pressures in their own colours (on request, not neon)
    textAt(p, lx, cy - 12, pressure(0), 36, "SemiBold", tpmsColor(pressures[0]), Qt::AlignRight, true);
    textAt(p, rx, cy - 12, pressure(1), 36, "SemiBold", tpmsColor(pressures[1]), Qt::AlignLeft, true);
    textAt(p, lx, cy + 44, pressure(2), 36, "SemiBold", tpmsColor(pressures[2]), Qt::AlignRight, true);
    textAt(p, rx, cy + 44, pressure(3), 36, "SemiBold", tpmsColor(pressures[3]), Qt::AlignLeft, true);

    const ScreenRecoder *rec = ScreenRecoder::instance;
    const bool rec_red = rec != nullptr && rec->isRecording() && rec->blinkOn();
    const QColor car_line = rec_red ? QColor(255, 59, 48) : NEON_FRAME;
    neonRect(p, QRectF(car).adjusted(1.5, 1.5, -1.5, -1.5), 14, car_line, 3,
             rec_red ? QBrush(QColor(255, 59, 48, 90)) : QBrush(Qt::NoBrush));
    // "REC" down the middle, a letter a line (on request, in place of the small box)
    glbFont(p, 26, "Bold");
    p.setPen(rec_red ? QColor(255, 255, 255) : QColor(170, 235, 255));
    const QString rec_text = "REC";
    const int letter_h = 29;
    for (int i = 0; i < rec_text.size(); ++i) {
      const QRect cell(car.left(), car.center().y() - letter_h * 3 / 2 + i * letter_h, car_w, letter_h);
      p.drawText(cell, Qt::AlignCenter, rec_text.mid(i, 1));
    }

    // the cruise gap as green bars in a green box (on request, in place of the stock cluster's picture; smaller, about
    // the bars' old size): one bar a step from the bottom up, the rest faint.
    // GC pilot: the distance button's gap (longitudinalPlan.autoGap, s20/controls/cruise_gap.py)
    int gap = sm["longitudinalPlan"].getLongitudinalPlan().getAutoGap();
    if (gap <= 0) gap = car_state.getCruiseState().getLeadDistanceBars();
    gap = std::clamp(gap, 1, 4);
    p.save();
    // on one line with the record car (its top and bottom), the gear box beside it the same size
    const int box_w = 100, box_h = car_h;
    const int box_x = x0 + half_w - 4;
    const int mid_y = cy;
    const QColor green(46, 204, 64);
    {
      const QRectF box(QRectF(box_x, car.top(), box_w, box_h).adjusted(1.5, 1.5, -1.5, -1.5));
      p.setPen(QPen(whiteA(217), 3));
      p.setBrush(whiteA(25));
      p.drawRoundedRect(box, 12, 12);
      const qreal pad = 10, space = 6;
      const qreal bar_h = (box.height() - 2 * pad - 3 * space) / 4;
      for (int i = 0; i < 4; ++i) {  // i 0 the bottom bar
        const QRectF bar(box.left() + pad, box.bottom() - pad - bar_h - i * (bar_h + space), box.width() - 2 * pad, bar_h);
        if (i < gap) {
          p.setPen(QPen(QColor(46, 204, 64, 90), 5));  // neon: the lit bars glow
          p.setBrush(QColor(120, 255, 140));
        } else {
          p.setPen(Qt::NoPen);
          p.setBrush(whiteA(38));
        }
        p.drawRoundedRect(bar, 4, 4);
      }
    }
    // right of it, the gear in a green box (on request, in place of the lead distance): P R N, the gear step in D
    // (g_blinker)
    {
      const int gear_x = (box_x + box_w + x1) / 2 - box_w / 2;
      const QRectF gbox(gear_x, car.top(), box_w, box_h);
      p.setPen(QPen(whiteA(217), 3));
      p.setBrush(whiteA(25));
      p.drawRoundedRect(gbox.adjusted(1.5, 1.5, -1.5, -1.5), 12, 12);
      neonText(p, gear_x + box_w / 2, mid_y + 28, gear_str_last, 78, "Bold", green, Qt::AlignHCenter, QColor(200, 255, 210));
      // a new gear pops up from the screen's middle into this box (g_blinker drawTextAnim)
      if (gear_changed) textAnimStart(gear_x + box_w / 2, mid_y + 28, gear_str_last, 78, CT_WHITE, show_gear_animation != 0);
    }
    p.restore();
  }

  p.restore();
}

// under the line: the speed camera / section sign or the speed bump picture, the distance under it (g_blinker's
// sizes, moved into the panel)
void GlbHudRenderer::drawSpeedLimit(QPainter &p, const QPoint &origin) {
  p.save();
  const SpeedCamera cam = speedCamera(*(uiState()->sm));

  bool section_shown = false;
  int limit_speed = 0;
  int left_dist = 0;
  const bool bump_detected = cam.cam_type == 22 && cam.cam_dist > 0;

  if (bump_detected) {
    left_dist = cam.cam_dist;
  } else if (cam.cam_limit > 0 && cam.cam_dist > 0) {
    limit_speed = cam.cam_limit;
    left_dist = cam.cam_dist;
  } else if (cam.sec_limit > 0 && cam.sec_dist > 0) {
    limit_speed = cam.sec_limit;
    left_dist = cam.sec_dist;
    section_shown = true;
  }

  const int radius_ = 154;
  const int x = origin.x();
  const int y = origin.y();
  QString str_left_dist;
  if (left_dist >= 1000) str_left_dist = QString::number(left_dist / 1000.f, 'f', 1) + "km";
  else if (left_dist > 0) str_left_dist = QString::number(left_dist) + "m";

  if (bump_detected) {
    const int icon_width = 123;
    const QRect icon_rect(x + (radius_ - icon_width) / 2, y, icon_width, radius_);
    if (!ic_speed_bump.isNull()) {
      p.drawPixmap(icon_rect, ic_speed_bump, ic_speed_bump.rect());
    } else {
      glbFont(p, 38, "Bold");
      p.setPen(QColor(255, 210, 0, 255));
      p.drawText(QRect(x, y, radius_, radius_), Qt::AlignCenter, "BUMP");
    }
    // on request the distance right of the picture, its bottom on the picture's bottom
    textAt(p, icon_rect.right() + 16, y + radius_ - 4, str_left_dist, 58, "Bold", QColor(255, 255, 255, 230),
           Qt::AlignLeft, true);
  } else if (limit_speed > 10 && limit_speed < 130) {
    QRect rect = QRect(x, y, radius_, radius_);
    // neon: a red glow around the sign
    p.setBrush(Qt::NoBrush);
    for (const auto &[w, alpha] : {std::pair<int, int>{22, 40}, {12, 80}}) {
      p.setPen(QPen(QColor(255, 40, 40, alpha), w));
      p.drawEllipse(QRectF(rect).adjusted(3, 3, -3, -3));
    }
    p.setPen(Qt::NoPen);
    p.setBrush(QBrush(QColor(255, 0, 0, 255)));
    p.drawEllipse(rect);

    p.setBrush(QBrush(QColor(255, 255, 255, 255)));
    const int tickness = 11;
    rect.adjust(tickness, tickness, -tickness, -tickness);
    p.drawEllipse(rect);

    // a rear camera: "후면 273m" coming up, "후면유지 120m" (the hold left) after it
    if (cam.cam_rear && left_dist > 0 && left_dist == cam.cam_dist)
      str_left_dist = QString::fromUtf8(cam.cam_rear_hold ? "후면유지 " : "후면 ") + str_left_dist;
    // section enforcement: "구간 1.2km", under it the average so far (red over the limit)
    if (section_shown && left_dist > 0) str_left_dist = QString::fromUtf8("구간 ") + str_left_dist;

    glbFont(p, 64, "Bold");
    p.setPen(QColor(0, 0, 0, 230));
    p.drawText(rect, Qt::AlignCenter, QString::number(limit_speed));

    // on request the distance right of the sign, the last line's bottom on the sign's bottom
    if (str_left_dist.length() > 0) {
      const int tx = x + radius_ + 16;
      const int bottom = y + radius_ - 4;
      // neon: the distance glowing cyan, the average red over the limit
      if (section_shown && cam.sec_avg > 0) {
        neonText(p, tx, bottom - 54, str_left_dist, 46, "Bold", NEON_CYAN);
        const bool over = cam.sec_avg > cam.sec_limit;
        neonText(p, tx, bottom, QString::fromUtf8("평균 %1").arg(cam.sec_avg), 46, "Bold",
                 over ? QColor(255, 60, 60) : NEON_CYAN, Qt::AlignLeft, over ? QColor(255, 120, 120) : QColor(190, 240, 255));
      } else {
        const bool long_label = cam.cam_rear || section_shown;
        neonText(p, tx, bottom, str_left_dist, long_label ? 46 : 58, "Bold", NEON_CYAN);
      }
    }
  }

  p.restore();
}

void GlbHudRenderer::drawInfoLine(QPainter &p) {
  drawCached(p, info_cache, info_last_render, QRect(0, 0, width(), 72), [&](QPainter &cp) { drawInfoLineContent(cp); });
  // the brand badge under the steering tune, right-aligned
  if (!ic_brand.isNull()) p.drawPixmap(width() - 20 - ic_brand.width(), 66, ic_brand);
}

// top line: CPU / GPU load and the battery's V / A on the left (on request), the steering tune on the right
void GlbHudRenderer::drawInfoLineContent(QPainter &p) {
  p.save();

  const SubMaster &sm = *(uiState()->sm);
  const auto live_params = sm["liveParameters"].getLiveParameters();
  const auto torque_state = sm["controlsState"].getControlsState().getLateralControlState().getTorqueState();

  // LT: torque lat accel factor / friction controlsd uses; SR: the steer ratio controlsd applies (carControl) / paramsd's
  QString right_str;
  right_str.sprintf("LT(%.2f/%.3f)  SR(%.2f/%.2f)", torque_state.getLatAccelFactor(), torque_state.getFriction(),
                    sm["carControl"].getCarControl().getSteerRatio(), live_params.getSteerRatio());

  glbFont(p, 34, "Regular");
  const QRect line(35, 12, width() - 55, 48);
  p.setPen(QColor(0xff, 0xff, 0xff, 200));
  p.drawText(line, Qt::AlignRight | Qt::AlignVCenter, right_str);

  // CPU: the cores' mean load, GPU: the kgsl load (-1 when the driver gives none: "--")
  const auto device_state = sm["deviceState"].getDeviceState();
  const auto cpu_list = device_state.getCpuUsagePercent();
  int cpu = -1;
  if (cpu_list.size() > 0) {
    int sum = 0;
    for (auto v : cpu_list) sum += v;
    cpu = (int)std::round(sum / (float)cpu_list.size());
  }
  const int gpu = device_state.getGpuUsagePercent();
  const auto pct = [](int v) { return v >= 0 ? QString::number(v) + "%" : QString("--"); };
  const QString load = QString("CPU %1   GPU %2   ").arg(pct(cpu), pct(gpu));
  // then the phone's battery voltage and current (on request here, not by the clock); the current green while charging
  const BatteryText &bat = batteryText();
  const QString volt = (bat.volt.isEmpty() ? QString("--V") : bat.volt) + "  ";
  const QString amp = bat.amp.isEmpty() ? QString("--A") : bat.amp;
  const QFontMetrics fm(p.font());
  int tx = 46;
  p.drawText(QRect(tx, 12, 900, 48), Qt::AlignLeft | Qt::AlignVCenter, load + volt);
  tx += fm.horizontalAdvance(load + volt);
  if (bat.charging) p.setPen(QColor(127, 211, 154, 230));
  p.drawText(QRect(tx, 12, 300, 48), Qt::AlignLeft | Qt::AlignVCenter, amp);

  p.restore();
}

// the steering mode dot: what steers now, lane lines blue, e2e
// yellow. Lane lines mode (lateralPlan.useLaneLines) is always blue; auto is blue while the lane centre pull trusts the
// lines at least half (modelV2.blendfulTrust), else yellow
void GlbHudRenderer::drawSteerModeDot(QPainter &p, const QPoint &c) {
  const SubMaster &sm = *(uiState()->sm);
  const bool lane_lines = sm["lateralPlan"].getLateralPlan().getUseLaneLines() ||
                          (steer_mode == 2 && sm["modelV2"].getModelV2().getBlendfulTrust() >= 0.5f);
  const QColor color = lane_lines ? QColor(0x2b, 0x8c, 0xf5) : QColor(0xf5, 0xc2, 0x2b);
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  const int r = 22;
  p.setPen(QPen(QColor(0, 0, 0, 120), 2));
  p.setBrush(color);
  p.drawEllipse(c, r, r);
  p.restore();
}

// GC pilot: the screen recorder's message (still saving / failed) for 2.5 s, right of the left panel
void GlbHudRenderer::drawBottomIcons(QPainter &p) {
  const ScreenRecoder *rec = ScreenRecoder::instance;
  const QString rec_msg = rec != nullptr ? rec->message() : QString();
  if (rec_msg.isEmpty()) return;
  p.save();
  glbFont(p, 42, "Bold");
  const int w = p.fontMetrics().horizontalAdvance(rec_msg) + 40;
  const QRect box(show_left_hud ? 520 : 40, 100, w, 64);
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(Qt::NoPen);
  p.setBrush(QColor(0, 0, 0, 170));
  p.drawRoundedRect(box, 32, 32);
  ctTextIn(p, box, rec_msg, 42, QColor(255, 255, 255));
  p.restore();
}

void GlbHudRenderer::textAnimStart(int x, int y, const QString &text, int size, const QColor &color, bool enabled) {
  if (!enabled) return;
  anim_x = x;
  anim_y = y;
  anim_text = text;
  anim_size = size;
  anim_color = color;
  anim_start = millis_since_boot();
}

// g_blinker: anim_time 130 -> 0 by 10 a frame at its 10 fps (1.3 s); from 100 down the text moves from the screen's
// middle (size 350) into the gear box (its size)
void GlbHudRenderer::drawTextAnim(QPainter &p) {
  if (anim_start == 0) return;
  const int anim_time = 130 - (int)(((uint64_t)millis_since_boot() - anim_start) / 10);
  if (anim_time <= 0) { anim_start = 0; return; }

  const int t = std::min(anim_time, 100);  // 100 (start) -> 0 (there)
  const int a_max = 100;
  const int x = (width() / 2 * t + anim_x * (a_max - t)) / a_max;
  const int y = ((height() - 400) * t + anim_y * (a_max - t)) / a_max;
  const int size = (350 * t + anim_size * (a_max - t)) / a_max;
  if (size < 1) return;

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);
  ctText(p, x, y, anim_text, size, anim_color, true, anim_time >= 100);
  p.restore();
}
