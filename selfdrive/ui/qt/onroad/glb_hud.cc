#include "selfdrive/ui/qt/onroad/glb_hud.h"
#include "selfdrive/ui/qt/onroad/navi_ctrl.h"
#include "selfdrive/ui/qt/onroad/traffic_light.h"
#include "selfdrive/ui/qt/screenrecorder/screenrecorder.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <initializer_list>
#include <string>
#include <vector>

#include <QDateTime>
#include <QFile>
#include <cstring>
#include <QFileInfo>
#include <QFontDatabase>
#include <QHash>
#include <QImageReader>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkInterface>
#include <QPainterPath>
#include <QPolygonF>
#include <QTransform>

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

// an icon of the top line (34 px, drawn from twice the size)
QPixmap infoIcon(const QString &name) {
  QImageReader reader("../assets/images/hud/" + name + ".svg");
  reader.setScaledSize(QSize(68, 68));
  QPixmap pm = QPixmap::fromImage(reader.read());
  pm.setDevicePixelRatio(2.0);
  return pm;
}

}  // namespace


GlbHudRenderer::GlbHudRenderer() {
  // g_blinker's fonts and the speed's brush writing (its digits only)
  static const bool fonts_loaded = []() {
    for (const char *f : {"opensans_regular.ttf", "opensans_bold.ttf", "opensans_semibold.ttf", "caveat_brush_digits.ttf"}) {
      QFontDatabase::addApplicationFont(QString("../assets/fonts/") + f);
    }
    return true;
  }();
  (void)fonts_loaded;

  ic_speed_bg = QPixmap("../assets/images/speed_bg.png");
  ic_brand = QPixmap("../assets/images/brand_badge.png").scaledToWidth(300, Qt::SmoothTransformation);
  ic_speed_bump = QPixmap("../assets/images/speed_bump.png");
  {
    const QImage wheel("../assets/images/hud_wheel.png");
    ic_wheel = QPixmap::fromImage(wheel);
  }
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
  atc_enabled = paramInt(params, "AutoTurnControl", 0) == 1;  // ATC on (any mode: steering only, speed only, steering and speed)
  pers_param = paramInt(params, "LongitudinalPersonality", 1);
  bump_speed = paramInt(params, "AutoNaviSpeedBumpSpeed", 35);
  if (bump_speed < 10 || bump_speed > 100) bump_speed = 35;
  show_gear_animation = paramInt(params, "ShowGearAnimation", 1);
  show_left_hud = paramInt(params, "S20ShowLeftHud", 1);
  show_navi_panel = paramInt(params, "S20ShowNaviPanel", 1);
  show_path_status_color = paramInt(params, "ShowPathStatusColor", 1);
  external_model = !params.get("JetlinkAddress").empty();
  external_model_status = params.get("JetlinkStatus");
  parallax_mode = paramInt(params, "ParallaxMode", 0);
  const std::string pressed = params.get("ParallaxOn");  // not set since the start: on (parallax_pilot.py read_switch)
  parallax_on = pressed != "0";

  // the server's sensors, once a second from modeld (selfdrive/modeld/remote_model.py STATE_FILE)
  external_fresh = false;
  external_temp = external_power = -1;
  QFile state("/dev/shm/jetlink_state.json");
  if (external_model && state.open(QIODevice::ReadOnly)) {
    external_fresh = std::abs(QFileInfo(state).lastModified().msecsTo(QDateTime::currentDateTime())) < 3000;
    const QJsonObject o = QJsonDocument::fromJson(state.readAll()).object();
    external_temp = o.value("temp_c").toDouble(-1);
    external_power = o.value("power_w").toDouble(-1);
    if (external_fresh) external_name = o.value("name").toString();
  }

  // the vehicle's GPS as the HUD phone's nav app is given it, once a second (s20/hud/remote_hud.py GPS_REPORT_FILE; src 1)
  vehicle_gps_acc = -1.f;
  QFile gps("/dev/shm/s20hud_gps.json");
  if (std::abs(QFileInfo(gps).lastModified().msecsTo(QDateTime::currentDateTime())) < 3500 && gps.open(QIODevice::ReadOnly)) {
    const QJsonObject o = QJsonDocument::fromJson(gps.readAll()).object();
    if (o.value("src").toInt() == 1) vehicle_gps_acc = o.value("acc").toDouble(-1);
  }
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
  // bottom tuning line (TP / LTP / AO / SAD / LAD): left out on request; no steering mode dot (always the model's steering)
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
  // fainter with the distance, gone at its end
  const QRectF track_box = model.track.boundingRect();
  QLinearGradient fade(0, std::min<qreal>(track_box.bottom(), height()), 0, track_box.top());
  for (const auto &[at, k] : {std::pair{0.0, 1.0}, {0.5, 0.75}, {1.0, 0.0}}) {
    QColor c = path_color;
    c.setAlphaF(path_color.alphaF() * k);
    fade.setColorAt(at, c);
  }
  painter.setBrush(fade);
  painter.drawPolygon(model.track);

  drawTireTrack(painter, model);
  painter.restore();
}

// TiphTech c3 (drawLaneCenterIndicator, tyre trajectory): a band along each edge of the tyre track,
// a sixth of its width, full colour at the edge fading to nothing inward. Green; the side the car leans to goes
// green -> yellow -> red with how close it is to the line (the red / orange blink from 0.5 m off the centre is left out
// on request).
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
  if (offset > 0.02f) {
    color_left = grad_color(danger);
  } else if (offset < -0.02f) {
    color_right = grad_color(danger);
  }

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(Qt::NoPen);
  const QRectF tire_box = tire.boundingRect();
  const qreal fade_from = std::min<qreal>(tire_box.bottom(), height()), fade_len = std::max<qreal>(1.0, fade_from - tire_box.top());
  auto band = [&](bool is_left, const QColor &side_color) {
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
        // fainter with the distance, as the path
        QColor color = side_color, clear = side_color;
        color.setAlphaF(std::clamp<qreal>(1.5 * (1.0 - (fade_from - mid.y()) / fade_len), 0.0, 1.0));
        clear.setAlpha(0);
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

  const bool lead_one_shown = model.lead_status[0] && std::isfinite(model.lead_left[0].x()) &&
                              std::isfinite(model.lead_left[0].y()) && std::isfinite(model.lead_right[0].x());
  const bool lead_two_shown = model.lead_status[1] && std::isfinite(model.lead_left[1].x()) &&
                              std::isfinite(model.lead_left[1].y()) && std::isfinite(model.lead_right[1].x());

  // as ichiropilot's _drawLockon (model_renderer.py) each frame's position and size follow the lead 1/6 a frame, and
  // are kept when the lead is gone; it starts where the lead is first seen
  auto ease = [](float &w, float &x, float &y, float w_raw, float x_raw, float y_raw) {
    if (w <= 0.0f) { w = w_raw; x = x_raw; y = y_raw; }
    w += (w_raw - w) / 6.0f;
    x += (x_raw - x) / 6.0f;
    y += (y_raw - y) / 6.0f;
  };
  if (lead_one_shown) {
    const float xl = model.lead_left[0].x(), xr = model.lead_right[0].x();
    // a close lead's projected width explodes: cap it
    ease(lead_box_w, lead_box_x, lead_box_y, std::clamp(xr - xl, LEAD_BOX_MIN_W, LEAD_BOX_MAX_W),
         std::clamp((xl + xr) / 2.0f, 200.0f, (float)width() - 200.0f),
         std::clamp((float)model.lead_left[0].y(), 150.0f, (float)height() - 120.0f));
  }
  if (lead_two_shown) {
    const float xl = model.lead_left[1].x(), xr = model.lead_right[1].x();
    ease(lead2_box_w, lead2_box_x, lead2_box_y, std::clamp(xr - xl, 80.0f, LEAD_BOX_MAX_W * 0.8f), (xl + xr) / 2.0f,
         model.lead_left[1].y());
  }

  // on request ichiropilot's lines from a lead's frame to a top corner of the screen: as there, the first lead's to the
  // right when it is not left of the second lead by more than 20 px (x0 > x1 - 20, the eased positions), else to the
  // left, and the second lead's always to the other side; eased 1/20 a frame
  const bool first_to_right = lead2_box_w <= 0.0f || lead_box_x > lead2_box_x - 20.0f;
  auto corner_line = [&](int i, const QRectF &box, bool to_right, const QColor &color) {
    const float from = to_right ? box.right() : box.left();
    const float to = to_right ? (float)width() : 0.0f;
    if (lead_line_from[i] < 0.0f) { lead_line_from[i] = from; lead_line_to[i] = to; }
    lead_line_from[i] += (from - lead_line_from[i]) / 20.0f;
    lead_line_to[i] += (to - lead_line_to[i]) / 20.0f;
    const float fx = std::clamp(lead_line_from[i], (float)box.left(), (float)box.right());
    p.setPen(QPen(color, 2));
    p.drawLine(QPointF(fx, box.top()), QPointF(lead_line_to[i], 0.0f));
  };

  // the second lead's frame (behind, first)
  if (lead_two_shown) {
    const float w2 = lead2_box_w;
    const float ly = lead2_box_y;
    const QRect box2((int)(lead2_box_x - w2 / 2 - 10), (int)(ly - w2 * 0.8f), (int)(w2 + 20), (int)(w2 * 0.8f));
    p.setPen(QPen(QColor(218, 111, 37, 255), 2));
    p.setBrush(QColor(0, 0, 0, 10));
    p.drawRoundedRect(box2, 15, 15);
    // to the other side from the first lead's line
    corner_line(1, box2, !first_to_right, QColor(218, 111, 37, 255));
  }

  if (lead_one_shown) {
    const float w1 = lead_box_w;
    const float cx = lead_box_x;
    const float ly = lead_box_y;

    // orange when the radar has the lead, blue when only the model
    const QColor stroke = model.lead_radar[0] ? QColor(255, 175, 3, 255) : QColor(0, 0, 255, 255);
    const QRect box((int)(cx - w1 / 2 - 10), (int)(ly - w1 * 0.8f), (int)(w1 + 20), (int)(w1 * 0.8f));
    p.setPen(QPen(stroke, 3));
    p.setBrush(QColor(0, 0, 0, 10));
    p.drawRoundedRect(box, 15, 15);

    // on request ichiropilot's acceleration meter (model_renderer.py _drawLockon), restyled on request: a whole rounded
    // gauge inside the frame's right edge, almost touching its right, top and bottom (as the original's meter at the
    // rect's right edge), with a zero line at its middle, filled from it up (green, the lead speeds up) or down (red, it
    // slows) with a gradient that brightens toward the tip and a soft glow; full at 1.5 m/s^2. The lead's acceleration
    // is the radar's aLeadK, eased 1/10 a frame
    const SubMaster &sm = *(uiState()->sm);
    const auto lead1 = sm["radarState"].getRadarState().getLeadOne();
    const float a_lead = (lead1.getStatus() && std::isfinite(lead1.getALeadK())) ? lead1.getALeadK() : 0.0f;
    lead_a_disp += (a_lead - lead_a_disp) / 10.0f;
    {
      const qreal gw = std::clamp<qreal>(box.width() * 0.07, 10.0, 16.0);   // gauge width
      const qreal inset = 3.0;   // inside the frame's 3 px line and its 15 px rounded corners
      const QRectF track(box.right() - inset - gw, box.top() + inset, gw, box.height() - 2 * inset);
      const qreal mid = track.center().y(), half = track.height() / 2.0;
      const qreal share = std::min<qreal>(std::abs(lead_a_disp) / 1.5, 1.0);
      p.setPen(QPen(QColor(255, 255, 255, 70), 1.5));
      p.setBrush(QColor(0, 0, 0, 110));
      p.drawRoundedRect(track, gw / 2, gw / 2);
      if (share * half > 1.0) {
        const bool up = lead_a_disp > 0.0f;
        const QColor base = up ? QColor(40, 220, 110) : QColor(255, 60, 60);
        const QColor tip = up ? QColor(170, 255, 190) : QColor(255, 175, 160);
        const qreal len = std::min(share * half, half - 2);
        const QRectF fill(track.left() + 2, up ? mid - len : mid, gw - 4, len);
        QLinearGradient g(0, mid, 0, up ? mid - len : mid + len);
        g.setColorAt(0, base);
        g.setColorAt(1, tip);
        // glow
        QColor glow = base;
        glow.setAlpha(70);
        p.setPen(Qt::NoPen);
        p.setBrush(glow);
        p.drawRoundedRect(fill.adjusted(-3, -2, 3, 2), gw / 2, gw / 2);
        p.setBrush(g);
        p.drawRoundedRect(fill, (gw - 4) / 2, (gw - 4) / 2);
      }
      // the zero line
      p.setPen(QPen(QColor(255, 255, 255, 200), 2, Qt::SolidLine, Qt::RoundCap));
      p.drawLine(QPointF(track.left() - 3, mid), QPointF(track.right() + 3, mid));
    }
    // the line to a top corner (toward the right without a second lead)
    corner_line(0, QRectF(box), first_to_right, stroke);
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
    navi_updated_at = navi_guidance_updated_at = navi_vehicle_updated_at = 0;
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
  navi_vehicle_updated_at = stream_times.contains("vehicle")
    ? stream_times.value("vehicle").toVariant().toULongLong()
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
  // free driving (no destination): TMAP still sends an empty guidance and gets the panel with its road name, Naver
  // sends only the vehicle stream; the same panel for it from a fresh road name
  const qint64 vehicle_age = wall_now - static_cast<qint64>(navi_vehicle_updated_at);
  const bool free_drive = !route_active && navi_vehicle_updated_at != 0 && vehicle_age >= -5000 && vehicle_age <= 3000 &&
                          !navi_road.trimmed().isEmpty();
  if (!show_navi_panel || !navi_fresh || !(route_active || free_drive)) {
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
  const bool navigation_available = atc_enabled && navigation_fresh && navi_distance >= 0 &&
                                    navigation_kind != NavigationKind::NONE;

  p.setPen(QPen(QColor(255, 255, 255, 220), std::max(1, qRound(2 * ui_scale))));
  p.setBrush(QColor(0, 0, 0, 150));
  p.drawRoundedRect(compact_box, qRound(30 * ui_scale), qRound(30 * ui_scale));

  QString title = navi_instruction;
  if (title.isEmpty() && !free_drive) title = navi_road;  // free driving: the road name only once, below
  if (title.isEmpty() && !free_drive) title = QString::fromUtf8("경로 안내");
  glbFont(p, std::max(18, qRound(30 * ui_scale)), "Bold");
  p.setPen(Qt::white);
  p.drawText(QRect(compact_box.x() + qRound(14 * ui_scale), compact_box.y() + qRound(4 * ui_scale),
                   compact_box.width() - qRound(28 * ui_scale), qRound(52 * ui_scale)),
             Qt::AlignLeft | Qt::AlignVCenter,
             QFontMetrics(p.font()).elidedText(title, Qt::ElideRight, compact_box.width() - qRound(28 * ui_scale)));

  // auto turn control badge (right of the title), from gcMan.atcType (the reference's ATC, s20/navi/atc.py), in
  // the HUD app's order (s20/hud/remote_hud.py noo_fields, HudService nooEventText):
  //   the driver's wheel canceled it: grey  ATC ✕;  the turn steered or a lane change running toward the route:
  //   blue / green  ATC ◀ / ATC ▶;  slowing for the turn (speed only, steering and speed; under the set speed):
  //   orange  감속 25km/h, with the side when ATC steers ("좌 감속 25km/h");  else the turn or fork ahead: green
  const SubMaster &sm = *(uiState()->sm);
  if (atc_enabled && sm.alive("gcMan")) {
    const auto cm = sm["gcMan"].getGcMan();
    const QString atc_type = QString::fromStdString(cm.getAtcType());
    QString atc_str;
    QColor atc_color;
    const bool left = atc_type.contains("left");
    const bool side = left || atc_type.contains("right");
    const bool acting = !atc_type.endsWith("prepare") && (atc_type.startsWith("turn ") || atc_type.startsWith("atc ") ||
                                                          atc_type.startsWith("fork "));
    const auto lc_state = sm["modelV2"].getModelV2().getMeta().getLaneChangeState();
    const bool lane_change = lc_state == cereal::LaneChangeState::LANE_CHANGE_STARTING ||
                             lc_state == cereal::LaneChangeState::LANE_CHANGE_FINISHING;
    const auto &cs = sm["carState"].getCarState();
    float set_kph = cs.getExState().getCruiseMaxSpeed();
    if (set_kph <= 0.f) set_kph = cs.getVCruiseCluster();
    const float atc_kph = cm.getDesiredSpeed();
    const bool slowing = cm.getDesiredSource() == "atc" && atc_kph > 0.f && atc_kph < 250.f &&
                         set_kph >= 10.f && set_kph < 255.f && atc_kph < set_kph - 0.5f;
    if (atc_type.endsWith("canceled")) {
      atc_str = QString::fromUtf8("ATC ✕");
      atc_color = QColor(96, 102, 110, 200);
    } else if (acting && (atc_type.startsWith("turn ") || lane_change)) {
      atc_str = left ? QString::fromUtf8("ATC ◀") : QString::fromUtf8("ATC ▶");
      atc_color = atc_type.startsWith("turn ") ? QColor(0, 90, 220, 220) : QColor(0, 170, 60, 220);
    } else if (slowing) {
      atc_str = QString::fromUtf8("%1감속 %2km/h").arg(side ? (left ? QString::fromUtf8("좌 ") : QString::fromUtf8("우 ")) : QString())
                                               .arg(qRound(atc_kph));
      atc_color = QColor(214, 120, 0, 230);
    } else if (acting) {
      atc_str = left ? QString::fromUtf8("ATC ◀") : QString::fromUtf8("ATC ▶");
      atc_color = QColor(0, 170, 60, 220);
    }

    if (!atc_str.isEmpty()) {
      glbFont(p, std::max(14, qRound(24 * ui_scale)), "Bold");
      const int pad = qRound(12 * ui_scale);
      const int badge_w = QFontMetrics(p.font()).horizontalAdvance(atc_str) + pad * 2;
      const int badge_h = qRound(38 * ui_scale);
      const QRect badge(compact_box.right() - qRound(14 * ui_scale) - badge_w,
                        compact_box.y() + qRound(10 * ui_scale), badge_w, badge_h);
      p.setPen(Qt::NoPen);
      p.setBrush(atc_color);
      p.drawRoundedRect(badge, qRound(10 * ui_scale), qRound(10 * ui_scale));
      p.setPen(Qt::white);
      p.drawText(badge, Qt::AlignCenter, atc_str);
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
    // the pictures as they are; while the auto turn control acts on the turn they blink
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
  const bool no_remain = navi_remain_distance < 0 || (free_drive && navi_remain_distance <= 0);  // Naver sends 0
  const QString distance_text = no_remain
      ? QString("--")
      : (distance_in_km ? QString::number(navi_remain_distance / 1000.0, 'f', 1) : QString::number(navi_remain_distance));
  const QString distance_unit = no_remain ? QString() : (distance_in_km ? QString("km") : QString("m"));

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

  p.restore();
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
const QColor TEXT_EDGE(0, 0, 0, 170);  // white text's soft dark edge

// a shape in a white-to-tint gradient over a glow in `glow` (three soft strokes of its outline)
void neonPath(QPainter &p, const QPainterPath &path, qreal top, qreal bottom, qreal k, const QColor &glow,
              const QColor &tint = QColor(190, 240, 255)) {
  p.save();
  p.setBrush(Qt::NoBrush);
  const std::pair<qreal, int> layers[] = {{26, 40}, {16, 70}, {8, 120}};
  for (const auto &[width, alpha] : layers) {
    QColor gc = glow;
    gc.setAlpha(alpha);
    p.setPen(QPen(gc, width * k, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    p.drawPath(path);
  }
  QLinearGradient lg(0, top, 0, bottom);
  lg.setColorAt(0, QColor(255, 255, 255));
  lg.setColorAt(1, tint);
  p.setPen(Qt::NoPen);
  p.setBrush(lg);
  p.drawPath(path);
  p.restore();
}

// the number in brush writing (on request), as tall as from `top` to `bottom` whatever its digits and at most `max_w` wide
void neonBrushNumber(QPainter &p, qreal cx, qreal top, qreal bottom, qreal max_w, const QString &text, const QColor &glow) {
  QFont f("Caveat Brush");
  f.setPixelSize(200);
  QPainterPath path, zero;
  path.addText(0, 0, f, text);
  zero.addText(0, 0, f, "0");
  const QRectF b = path.boundingRect();
  if (b.isEmpty()) return;
  const qreal scale = (bottom - top) / zero.boundingRect().height();
  path = QTransform::fromTranslate(cx, bottom).scale(std::min(scale, max_w / b.width()), (bottom - top) / b.height())
         .translate(-b.center().x(), -b.bottom()).map(path);
  neonPath(p, path, top, bottom, 1.2, glow);
}

// the text in a white-to-tint gradient over a glow in `glow`, wider for bigger text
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
  neonPath(p, path, baseline - size * 0.75, baseline, std::max(0.35, size / 150.0), glow, tint);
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

// a straight stroke of a wide brush from left to right (on request): a blotted, ragged start, a full body and the bristles
// running dry into long thin points, with a few loose flecks. Drawn on 1850 x 236, scaled to w x h
QImage brushImage(qreal w, qreal h, const QColor &col) {
  static const QPolygonF body({
    {110, 14}, {113, 2}, {131, 9}, {160, 8}, {161, 2}, {225, 4}, {368, 17}, {362, 27}, {525, 33}, {705, 30}, {865, 33},
    {962, 34}, {868, 37}, {884, 40}, {1245, 43}, {1220, 48}, {1236, 53}, {1458, 54}, {1397, 58}, {1420, 67}, {1650, 66},
    {1670, 73}, {1755, 79}, {1848, 86}, {1760, 92}, {1646, 96}, {1670, 104}, {1791, 105}, {1726, 111}, {1704, 119},
    {1827, 121}, {1726, 126}, {1434, 132}, {1440, 136}, {1622, 138}, {1450, 144}, {1486, 149}, {1625, 150}, {1786, 153},
    {1774, 159}, {1704, 155}, {1502, 157}, {1710, 161}, {1526, 165}, {1332, 173}, {1427, 170}, {1404, 178}, {1330, 182},
    {1750, 188}, {1308, 192}, {1326, 199}, {1480, 200}, {1404, 205}, {1254, 208}, {1332, 211}, {1274, 214}, {985, 207},
    {873, 207}, {986, 212}, {884, 215}, {524, 227}, {254, 236}, {60, 227}, {79, 205}});
  // the blots at the start, round
  static const QPolygonF start({{79, 205}, {44, 195}, {16, 181}, {24, 168}, {50, 160}, {70, 161}, {68, 151}, {24, 152}, {0, 136}, {10, 119}, {44, 110}});
  static const QPolygonF ragged({{44, 110}, {34, 100}, {46, 93}, {22, 68}, {44, 60}, {23, 45}, {43, 34}, {50, 21}, {80, 18}, {86, 23}, {110, 14}});
  static const std::vector<QPolygonF> slits = {
    QPolygonF({{923, 168}, {1170, 168}, {1254, 163}, {1502, 157}, {1526, 165}, {1332, 173}, {1300, 176}, {1105, 174}, {925, 172}}),
    QPolygonF({{1264, 147}, {1294, 143}, {1392, 143}, {1412, 147}, {1326, 149}}),
    QPolygonF(QRectF(1105, 47, 28, 4)), QPolygonF(QRectF(1177, 142, 21, 4)), QPolygonF(QRectF(1366, 135, 24, 3)),
    QPolygonF(QRectF(1196, 178, 72, 4)), QPolygonF(QRectF(1125, 205, 14, 3)), QPolygonF(QRectF(1371, 65, 21, 2))};
  static const std::vector<QPolygonF> flecks = {
    QPolygonF({{6, 15}, {30, 10}, {53, 17}, {30, 19}}), QPolygonF({{1280, 37}, {1296, 40}, {1290, 43}}),
    QPolygonF({{1540, 205}, {1592, 196}, {1596, 203}, {1616, 210}, {1566, 207}})};

  QPainterPath path;
  path.addPolygon(body);
  for (int i = 1; i + 1 < start.size(); i++) path.quadTo(start[i], (start[i] + start[i + 1]) / 2);
  for (const QPointF &pt : ragged) path.lineTo(pt);
  path.closeSubpath();
  QPainterPath holes;
  for (const QPolygonF &slit : slits) holes.addPolygon(slit), holes.closeSubpath();
  path = path.subtracted(holes);
  for (const QPolygonF &fleck : flecks) path.addPolygon(fleck), path.closeSubpath();

  const qreal pad = h * 0.6;
  QImage img(QSize(int(w + 2 * pad), int(h + 2 * pad)), QImage::Format_ARGB32_Premultiplied);
  img.fill(Qt::transparent);
  QPainter p(&img);
  p.setRenderHint(QPainter::Antialiasing);
  path = QTransform::fromTranslate(pad, pad).scale(w / 1850.0, h / 236.0).map(path);
  // the neon glow, faint
  p.setBrush(Qt::NoBrush);
  for (const qreal width : {14.0, 8.0}) {
    QColor glow = col;
    glow.setAlpha(22);
    p.setPen(QPen(glow, width, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    p.drawPath(path);
  }
  p.fillPath(path, col);
  return img;
}

// the stroke drawn once per colour and size, then reused
void brushLine(QPainter &p, qreal x, qreal y, qreal w, const QColor &col, qreal h) {
  static QHash<QString, QImage> cache;
  const QString key = QString("%1_%2_%3").arg(col.rgba()).arg(w).arg(h);
  auto it = cache.find(key);
  if (it == cache.end()) it = cache.insert(key, brushImage(w, h, col));
  p.drawImage(QPointF(x - h * 0.6, y - it->height() / 2.0), *it);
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
QRect parallax_button_rect;  // the Parallax button under the Jetson box, a little larger than drawn
bool parallax_shown_on = false;  // what it shows now: the next tap turns it over
uint64_t parallax_tapped_at = 0;
QRect personality_button_rect;  // the driving personality button, a little larger than drawn, in the camera view's pixels
// the personality a tap set, used for the next tap for a second (selfdrived reads the setting every 0.1 s)
int personality_tapped = -1;
uint64_t personality_tapped_at = 0;
int personality_shown = -1;  // what the button shows now: the next tap steps from it

}  // namespace

QColor GlbHudRenderer::statusColor(const UIState &s) {
  const auto ss = (*s.sm)["selfdriveState"].getSelfdriveState();
  if (s.scene.started && s.sm->rcv_frame("selfdriveState") >= s.scene.started_frame) {
    if (ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::USER_PROMPT) return QColor(0xDA, 0x6F, 0x25);
    if (ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::CRITICAL) return QColor(0xC9, 0x22, 0x31);
  }
  // engaged / overriding in the neon bar's colour under the speed (on request)
  return s.status == STATUS_DISENGAGED ? QColor(0x80, 0x80, 0x80) : NEON_CYAN;
}

QRect GlbHudRenderer::recordButtonRect() { return record_button_rect; }

QRect GlbHudRenderer::personalityButtonRect() { return personality_button_rect; }

QRect GlbHudRenderer::parallaxButtonRect() { return parallax_button_rect; }

// GC pilot: a tap lets the small network beside the big model drive with it, or stops it at once (ParallaxOn, read by plannerd
// four times a second; not set again at every start)
void GlbHudRenderer::toggleParallax() {
  parallax_shown_on = !parallax_shown_on;
  parallax_tapped_at = millis_since_boot();
  Params().putBoolNonBlocking("ParallaxOn", parallax_shown_on);
}

// GC pilot: a tap on the driving personality button steps it SPORT (aggressive) -> NORMAL (standard) -> ECO (relaxed)
// -> SPORT into the setting (LongitudinalPersonality), which selfdrived reads every 0.1 s
void GlbHudRenderer::cyclePersonality() {
  const uint64_t now = millis_since_boot();
  int pers = personality_shown;
  if (personality_tapped >= 0 && now - personality_tapped_at < 1000) pers = personality_tapped;
  if (pers < 0 || pers > 2) pers = 1;
  const int next = (pers + 1) % 3;
  personality_tapped = next;
  personality_tapped_at = now;
  Params().putNonBlocking("LongitudinalPersonality", std::to_string(next));
}

void GlbHudRenderer::drawMainHud(QPainter &p) {
  if (!show_left_hud) {  // g_blinker LEFT HUD PANEL off
    record_button_rect = QRect();
    personality_button_rect = QRect();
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
    textAt(p, x1, base, now.toString("HH:mm"), 44, "Bold", CT_WHITE, Qt::AlignRight, true);  // the time at the right edge
    // no line under the clock row (on request)
  }

  // the gear (for its box at the bottom), then the speed, the set speed and the speed applied now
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
  // cyan steady) with a line under it; on the right a white box in two: the speed applied now and why
  // ("커브 65", "OP" with no slowdown) over the set speed ("SET" with none); no ACC / E2E / OFF (on request)
  {
    const int area_top = top_y + 168;
    const float v_ego_disp = std::max(0.0f, (float)car_state.getVEgoCluster()) * ms_to_disp;
    const QString speed_str = QString::number((int)(v_ego_disp + 0.5f));
    const float a_ego = car_state.getAEgo();
    const QColor glow = a_ego > 0.25f ? QColor(60, 220, 120) : a_ego < -0.35f ? QColor(255, 70, 70) : NEON_CYAN;
    // on request the speed over the middle of a brush stroke: its top in line with the box's top, the stroke's bottom with
    // the box's bottom (three digits as tall, only narrower)
    const int speed_x = x0 + 127;
    neonBrushNumber(p, speed_x, area_top + 7, area_top + 143, 240, speed_str, glow);
    brushLine(p, speed_x - 131, area_top + 188, 262, glow, 34);

    // set speed (g_blinker: sccSmoother.cruiseMaxSpeed while openpilot is engaged; here carState.exState.cruiseMaxSpeed,
    // vCruiseCluster when the car port leaves it 0, and selfdriveState.enabled)
    float cruise_max = ex_state.getCruiseMaxSpeed();
    if (cruise_max <= 0.f) cruise_max = car_state.getVCruiseCluster();
    const bool is_cruise_set = s->engaged() && cruise_max >= 10.0f && cruise_max < 255.0f;
    const QRectF box(x1 - 150, area_top + 8, 150, 198);
    const int box_x = (int)box.center().x(), box_mid = (int)box.center().y();
    p.setPen(QPen(whiteA(217), 3));  // the set speed, gap and gear boxes in white (on request)
    p.setBrush(whiteA(25));
    p.drawRoundedRect(box, 26, 26);
    p.drawLine(QPointF(box.left(), box_mid), QPointF(box.right(), box_mid));
    if (is_cruise_set) {
      textAt(p, box_x, box_mid + 71, QString::number((int)(cruise_max * kph_to_disp + 0.5f)), 62, "Bold", CT_WHITE, Qt::AlignHCenter, true);
    } else {
      textAt(p, box_x, box_mid + 66, "SET", 46, "Bold", CT_WHITE, Qt::AlignHCenter, true);
    }

    // the speed applied now and why, as the reference HUD: the lowest of the nav limiter's apply_kph / apply_source
    // (cameras, bumps, sections, route curve), the auto turn control's speed, the speed the model slows to for a curve
    // (longitudinalPlan.curveSpeedKph) and carState.exState.applyMaxSpeed (lowered behind a slower lead).
    // The reason in a small label over the number, in the box over the set speed
    struct Slow { float kph; QString source; };
    std::vector<Slow> slows;
    const NaviCtrl ctrl = readNaviCtrl();
    if (ctrl.fresh && ctrl.apply_kph > 0 && !ctrl.apply_source.isEmpty()) {
      slows.push_back({ctrl.apply_kph, ctrl.apply_source});
    }
    // the auto turn control's speed for the turn (ATC on, speed only or steering and speed), the reference's "atc"
    if (sm.alive("gcMan")) {
      const auto cm = sm["gcMan"].getGcMan();
      if (cm.getDesiredSpeed() > 0 && cm.getDesiredSpeed() < 250) slows.push_back({(float)cm.getDesiredSpeed(), "atc"});
    }
    const float curve_kph = sm["longitudinalPlan"].getLongitudinalPlan().getCurveSpeedKph();
    if (curve_kph > 0.5f) slows.push_back({curve_kph, "curve"});
    // a stop for a light: down to 0, while the planner makes it (the "신호감지 정지" alert)
    if (sm.alive("longitudinalPlan") && sm["longitudinalPlan"].getLongitudinalPlan().getSignalStopGo() == 1) slows.push_back({0.f, "signal"});
    const float apply_max = ex_state.getApplyMaxSpeed();
    const bool lead = sm.alive("radarState") && sm["radarState"].getRadarState().getLeadOne().getStatus();
    if (apply_max > 0.5f) slows.push_back({apply_max, ex_state.getCurveLimited() ? "curve" : lead ? "LEAD" : "apply"});
    const Slow *slow = nullptr;
    for (const Slow &c : slows) {
      if (is_cruise_set && c.kph < cruise_max - 0.5f && (slow == nullptr || c.kph < slow->kph)) slow = &c;
    }
    if (slow != nullptr) {
      static const QMap<QString, QString> REASONS = {
        {"curve", "커브"}, {"route", "커브"}, {"cam", "카메라"}, {"section", "구간단속"}, {"bump", "방지턱"},
        {"noo", "회전"}, {"atc", "회전"}, {"signal", "신호"},
      };
      const QColor color(255, 165, 0);
      textAt(p, box_x, box_mid - 64, REASONS.value(slow->source, slow->source.left(8)), 26, "Bold", color, Qt::AlignHCenter, true);
      textAt(p, box_x, box_mid - 14, QString::number((int)(slow->kph * kph_to_disp + 0.5f)), 54, "Bold", color, Qt::AlignHCenter, true);
    } else {
      textAt(p, box_x, box_mid - 33, "OP", 46, "Bold", CT_WHITE, Qt::AlignHCenter, true);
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
    const int fs = 28;  // white so it reads at a glance (on request a little smaller than 32, the personality bigger)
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

    // the driving personality (LongitudinalPersonality, this button only; the drive modes are taken out
    // on request): three of them (on request), SPORT (aggressive) red, NORMAL (standard) grey, ECO (relaxed) green
    static const char *pers_names[] = {"SPORT", "NORMAL", "ECO"};
    // selfdrived's personality while it runs; the setting itself when it does not (the screen test runs no selfdrived:
    // there the button went back to the last selfdriveState's value a second after a tap)
    int pers = sm.alive("selfdriveState") ? (int)sm["selfdriveState"].getSelfdriveState().getPersonality() : pers_param;
    // a tap shows its choice at once, before selfdrived has read it (at most 0.1 s)
    if (personality_tapped >= 0 && millis_since_boot() - personality_tapped_at < 1000) pers = personality_tapped;
    if (pers < 0 || pers > 2) pers = 1;  // none yet: NORMAL
    personality_shown = pers;
    const QString name = QString::fromUtf8(pers_names[pers]);
    // a longer name (NORMAL) gets a smaller font so its box is no wider than SPORT's (it would cover the GPU temperature)
    const int max_w = textWidth("SPORT", 34, "Bold");
    int pfs = 34;
    while (pfs > 24 && textWidth(name, pfs, "Bold") > max_w) pfs--;
    const int box_w = textWidth(name, pfs, "Bold") + 28, box_h = 56;
    const QRectF pbox(x1 - box_w, bottom_base - 42, box_w, box_h);
    // the HUD app's mode box has the same colours (s20/hud/remote_hud.py PERSONALITY_HUD)
    static const QColor pers_colors[] = {QColor(201, 34, 49, 220), QColor(130, 130, 130, 220), QColor(0, 203, 0, 220)};
    neonPill(p, pbox.adjusted(-6, 0, 0, 0), pers_colors[pers], name, pfs);  // neon chip (on request)
    // a tap steps it (onroad_home.cc mousePressEvent); a little larger than drawn so it is easy to hit while driving,
    // its top stays under the tyre pressure row's record area
    personality_button_rect = pbox.adjusted(-6 - 24, -10, 10, 14).toRect();
    // a new personality pops up from the screen's middle into the button (as the gear)
    if (pers_last >= 0 && pers != pers_last) {
      const QColor c = pers_colors[pers];
      textAnimStart((int)pbox.center().x() - 3, (int)pbox.center().y() + pfs / 2 - 2, name, pfs, QColor(c.red(), c.green(), c.blue()), true, 175);
    }
    pers_last = pers;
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
    p.setPen(QColor(255, 255, 255));  // white (on request)
    const QString rec_text = "REC";
    const int letter_h = 29;
    for (int i = 0; i < rec_text.size(); ++i) {
      const QRect cell(car.left(), car.center().y() - letter_h * 3 / 2 + i * letter_h, car_w, letter_h);
      p.drawText(cell, Qt::AlignCenter, rec_text.mid(i, 1));
    }

    // the cruise gap as green bars in a green box (on request, in place of the stock cluster's picture; smaller, about
    // the bars' old size): one bar a step from the bottom up, the rest faint.
    // GC pilot: the distance button's gap (longitudinalPlan.autoGap, SccGapAdjust)
    int gap = sm["longitudinalPlan"].getLongitudinalPlan().getAutoGap();
    if (gap <= 0) gap = car_state.getCruiseState().getLeadDistanceBars();
    gap = std::clamp(gap, 1, 4);
    p.save();
    // on one line with the record car (its top and bottom), the gear box beside it the same size
    const int box_w = 100, box_h = car_h;
    const int box_x = x0 + half_w - 4;
    const int mid_y = cy;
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
    // right of it, the gear in a box (on request, in place of the lead distance): P R N, the gear step in D
    // (g_blinker)
    {
      const int gear_x = (box_x + box_w + x1) / 2 - box_w / 2;
      const QRectF gbox(gear_x, car.top(), box_w, box_h);
      p.setPen(QPen(whiteA(217), 3));
      p.setBrush(whiteA(25));
      p.drawRoundedRect(gbox.adjusted(1.5, 1.5, -1.5, -1.5), 12, 12);
      // white over a soft dark edge (on request)
      neonText(p, gear_x + box_w / 2, mid_y + 28, gear_str_last, 78, "Bold", TEXT_EDGE, Qt::AlignHCenter, Qt::white);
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
      // white over a soft dark edge (on request), the section's average red over the limit
      if (section_shown && cam.sec_avg > 0) {
        neonText(p, tx, bottom - 54, str_left_dist, 46, "Bold", TEXT_EDGE, Qt::AlignLeft, Qt::white);
        const bool over = cam.sec_avg > cam.sec_limit;
        neonText(p, tx, bottom, QString::fromUtf8("평균 %1").arg(cam.sec_avg), 46, "Bold",
                 over ? QColor(255, 60, 60) : TEXT_EDGE, Qt::AlignLeft, over ? QColor(255, 120, 120) : QColor(Qt::white));
      } else {
        const bool long_label = cam.cam_rear || section_shown;
        neonText(p, tx, bottom, str_left_dist, long_label ? 46 : 58, "Bold", TEXT_EDGE, Qt::AlignLeft, Qt::white);
      }
    }
  } else if (!ic_wheel.isNull()) {
    // on request with no camera or bump ahead: a sign as the speed camera's, its ring in the border's colour (grey off,
    // neon cyan engaged, orange / red with an alert) and the HUD app's wheel on the white face, turning with the steering
    const auto car_state = (*(uiState()->sm))["carState"].getCarState();
    const QColor ring = statusColor(*uiState());
    QRectF rect(x, y, radius_, radius_);
    p.setRenderHint(QPainter::Antialiasing);
    p.setRenderHint(QPainter::SmoothPixmapTransform);
    // neon: a glow around the sign in the ring's colour
    p.setBrush(Qt::NoBrush);
    for (const auto &[w, alpha] : {std::pair<int, int>{22, 40}, {12, 80}}) {
      QColor gc = ring;
      gc.setAlpha(alpha);
      p.setPen(QPen(gc, w));
      p.drawEllipse(rect.adjusted(3, 3, -3, -3));
    }
    p.setPen(Qt::NoPen);
    p.setBrush(ring);
    p.drawEllipse(rect);
    p.setBrush(QColor(255, 255, 255));
    const int tickness = 11;
    rect.adjust(tickness, tickness, -tickness, -tickness);
    p.drawEllipse(rect);
    p.save();
    p.translate(rect.center());
    p.rotate(-car_state.getSteeringAngleDeg());  // left +, the wheel turns left
    // the rim's centre in the picture is a little above and left of the picture's centre (127.25, 124.78 of 256,
    // fitted to the rim): put the rim's centre on the face's and turn about it
    const qreal size = rect.width() * 0.96;
    const qreal rim_cx = size * 127.25 / 256.0, rim_cy = size * 124.78 / 256.0;
    p.drawPixmap(QRectF(-rim_cx, -rim_cy, size, size), ic_wheel, QRectF(ic_wheel.rect()));
    p.restore();
  }

  p.restore();
}

void GlbHudRenderer::drawInfoLine(QPainter &p) {
  drawCached(p, info_cache, info_last_render, QRect(0, 0, width(), 108), [&](QPainter &cp) { drawInfoLineContent(cp); });
  // the brand badge under the steering tune, right-aligned
  if (!ic_brand.isNull()) p.drawPixmap(width() - 20 - ic_brand.width(), 66, ic_brand);
  if (external_model) {
    const QRect box(width() - 20 - 300, 204, 300, 282);
    drawCached(p, external_cache, external_last_render, box.adjusted(-4, -4, 4, 4), [&](QPainter &cp) { drawExternalModel(cp, box); });
  }
  drawParallax(p);
}

// top line: CPU / GPU load, the battery's V / A and the vehicle's GPS accuracy on the left (on request), the steering
// tune on the right
void GlbHudRenderer::drawInfoLineContent(QPainter &p) {
  p.save();

  const SubMaster &sm = *(uiState()->sm);
  const auto live_params = sm["liveParameters"].getLiveParameters();
  const auto torque_state = sm["controlsState"].getControlsState().getLateralControlState().getTorqueState();

  // the driving model, then LT: torque lat accel factor / friction controlsd uses; SR: the steer ratio controlsd applies
  // (carControl) / paramsd's
  QString right_str;
  right_str.sprintf("LT(%.2f/%.3f)  SR(%.2f/%.2f)", torque_state.getLatAccelFactor(), torque_state.getFriction(),
                    sm["carControl"].getCarControl().getSteerRatio(), live_params.getSteerRatio());
  const bool big = sm.alive("modelV2") && sm["modelV2"].getModelV2().getBig();
  const QString external = external_name.isEmpty() ? QString::fromUtf8("외부 모델") : external_name;  // the server's name for it
  right_str = (big ? external : QString("Scarab")) + "  " + right_str;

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
  tx += fm.horizontalAdvance(amp) + fm.horizontalAdvance("   ");

  // then the vehicle's GPS, which the HUD phone's nav app uses (on request, the S20's own before): the GPS icon and the
  // accuracy, nothing when it does not come
  if (vehicle_gps_acc > 0.f && vehicle_gps_acc < 100.f) {
    static const QPixmap gps_icon = infoIcon("gps");
    p.drawPixmap(tx, 19, gps_icon);
    tx += 34 + 8;
    p.setPen(QColor(0xff, 0xff, 0xff, 200));
    p.drawText(QRect(tx, 12, 300, 48), Qt::AlignLeft | Qt::AlignVCenter, "GPS " + QString::number(vehicle_gps_acc, 'f', 1) + "m");
  }

  p.restore();
}

// the external model's box under the brand badge (on request), as the left panels: the time of a frame while it drives,
// the server's temperature and power ("--" for what is not there), and in words how it is (JetlinkStatus,
// selfdrive/modeld/remote_model.py). Not drawn when no server is set
void GlbHudRenderer::drawExternalModel(QPainter &p, const QRect &box) {
  const SubMaster &sm = *(uiState()->sm);
  const auto model = sm["modelV2"].getModelV2();
  const bool alive = sm.alive("modelV2");
  const bool driving = alive && model.getBig();
  const double ms = model.getModelExecutionTime() * 1000;
  const bool hot = external_fresh && external_temp >= 80, too_hot = external_fresh && external_temp >= 95;
  const QColor good(74, 222, 128), warn(244, 172, 54), bad(255, 90, 90), ink(255, 255, 255, 200);

  const auto says = [&]() -> std::pair<const char *, QColor> {
    const std::string &status = external_model_status;
    if (!alive) return {"-", ink};
    if (driving) {
      if (too_hot) return {"HOT 너무 뜨거움", bad};
      if (ms > 50) return {"SLOW 응답 느림", warn};
      if (hot) return {"HOT 뜨거움", warn};
      return {"빅모델 주행 중", good};
    }
    // it takes over only while nothing is in control
    if (status == "ready" || status == "running") return {uiState()->engaged() ? "READY 해제 시 전환" : "READY 준비 완료", good};
    if (status == "reconnecting") return {"RETRY 재연결 중", warn};
    if (status == "not connected" || status.empty()) return {"연결 대기 중", warn};
    if (status == "preparing") return {"모델 준비 중", warn};
    if (status == "no model on the server") return {"ERROR 모델 없음", bad};
    if (status == "unsupported model") return {"ERROR 안 맞는 모델", bad};
    if (status == "invalid address") return {"ERROR 주소 오류", bad};
    return {"ERROR", bad};
  }();

  p.setPen(QPen(QColor(255, 255, 255, 230), 3));
  p.setBrush(QColor(0, 0, 0, 110));
  p.drawRoundedRect(box, 30, 30);

  static const QPixmap icon = infoIcon("model");
  p.drawPixmap(box.x() + 20, box.y() + 17, icon);
  glbFont(p, 34, "Bold");
  p.setPen(CT_WHITE);
  p.drawText(QRect(box.x() + 62, box.y() + 8, 180, 52), Qt::AlignLeft | Qt::AlignVCenter, "Jetson");
  p.setPen(Qt::NoPen);
  p.setBrush(says.second);
  p.drawEllipse(QPointF(box.right() - 34, box.y() + 34), 9, 9);
  p.setPen(QPen(QColor(255, 255, 255, 90), 2));
  p.drawLine(box.x() + 20, box.y() + 64, box.right() - 20, box.y() + 64);

  const auto number = [](bool there, double v, const QString &unit) {
    return there && v >= 0 ? QString::number(std::lround(v)) + unit : QString("--");
  };
  const struct { QString name, value; QColor color; } rows[] = {
    {QString::fromUtf8("속도"), number(driving, ms, "ms"), !driving ? ink : ms > 50 ? warn : good},
    {QString::fromUtf8("온도"), number(external_fresh, external_temp, QString::fromUtf8("°")), too_hot ? bad : hot ? warn : CT_WHITE},
    {QString::fromUtf8("전력"), number(external_fresh, external_power, "W"), CT_WHITE},
  };
  int y = box.y() + 68;
  for (const auto &row : rows) {
    glbFont(p, 32, "Regular");
    p.setPen(ink);
    p.drawText(QRect(box.x() + 24, y, 140, 50), Qt::AlignLeft | Qt::AlignVCenter, row.name);
    glbFont(p, 38, "Bold");
    p.setPen(row.color);
    p.drawText(QRect(box.x(), y, box.width() - 24, 50), Qt::AlignRight | Qt::AlignVCenter, row.value);
    y += 48;
  }
  p.setPen(QPen(QColor(255, 255, 255, 90), 2));
  p.drawLine(box.x() + 20, y + 5, box.right() - 20, y + 5);
  glbFont(p, 28, "Bold");
  p.setPen(says.second);
  p.drawText(QRect(box.x(), y + 6, box.width(), box.bottom() - y - 8), Qt::AlignCenter, QString::fromUtf8(says.first));
}

// the button of the small network beside the big model (selfdrive/controls/lib/parallax_pilot.py), only while its setting lets it
// drive: what it does now in a word. States: parallax_auto.py
void GlbHudRenderer::drawParallax(QPainter &p) {
  parallax_button_rect = QRect();
  if (!external_model || parallax_mode < 2) return;
  const uint64_t now = millis_since_boot();
  const bool tapped = parallax_tapped_at != 0 && now - parallax_tapped_at < 1200;  // a tap shows at once
  if (!tapped) parallax_shown_on = parallax_on;
  const SubMaster &sm = *(uiState()->sm);
  const auto plan = sm["longitudinalPlan"].getLongitudinalPlan();
  int state = sm.alive("longitudinalPlan") ? plan.getParallaxState() : 8;
  if (!parallax_shown_on) state = 1;
  else if (state <= 1) state = 2;

  static const char *const names[] = {"", "꺼짐", "대기", "켜짐", "교차로", "출발", "커브", "앞차", "준비 중"};
  const bool active = state >= 3 && state <= 7;
  const QColor good(74, 222, 128), warn(244, 172, 54), off(170, 170, 170);
  const QColor c = state == 1 ? off : state == 8 ? warn : active ? good : NEON_CYAN;
  QString text = QString::fromUtf8(names[std::clamp(state, 0, 8)]);
  if (active) text += plan.getParallaxLower() ? QString::fromUtf8(" 감속") : plan.getParallaxSteer() ? QString::fromUtf8(" 핸들") : QString();

  const QRect box(width() - 20 - 300, 504, 300, 112);
  parallax_button_rect = box.adjusted(-16, -10, 16, 16);
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setPen(QPen(c, 4));
  p.setBrush(active ? QColor(20, 90, 50, 190) : QColor(0, 0, 0, 130));
  p.drawRoundedRect(box, 30, 30);
  glbFont(p, 28, "Regular");
  p.setPen(QColor(255, 255, 255, 210));
  p.drawText(QRect(box.x(), box.y() + 8, box.width(), 38), Qt::AlignCenter, QString::fromUtf8("패럴랙스 · ") + (plan.getParallaxJetson() ? QString::fromUtf8("젯슨") : QString("S20")));
  glbFont(p, 42, "Bold");
  p.setPen(active ? CT_WHITE : c);
  p.drawText(QRect(box.x(), box.y() + 46, box.width(), 56), Qt::AlignCenter, text);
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

void GlbHudRenderer::textAnimStart(int x, int y, const QString &text, int size, const QColor &color, bool enabled, int from_size) {
  if (!enabled) return;
  anim_from_size = from_size;
  anim_x = x;
  anim_y = y;
  anim_text = text;
  anim_size = size;
  anim_color = color;
  anim_start = millis_since_boot();
}

// g_blinker: anim_time 130 -> 0 by 10 a frame at its 10 fps (1.3 s); from 100 down the text moves from the screen's
// middle (size 350, the personality 175) into the gear box (its size)
void GlbHudRenderer::drawTextAnim(QPainter &p) {
  if (anim_start == 0) return;
  const int anim_time = 130 - (int)(((uint64_t)millis_since_boot() - anim_start) / 10);
  if (anim_time <= 0) { anim_start = 0; return; }

  const int t = std::min(anim_time, 100);  // 100 (start) -> 0 (there)
  const int a_max = 100;
  const int x = (width() / 2 * t + anim_x * (a_max - t)) / a_max;
  const int y = ((height() - 400) * t + anim_y * (a_max - t)) / a_max;
  const int size = (anim_from_size * t + anim_size * (a_max - t)) / a_max;
  if (size < 1) return;

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);
  ctText(p, x, y, anim_text, size, anim_color, true, anim_time >= 100);
  p.restore();
}
