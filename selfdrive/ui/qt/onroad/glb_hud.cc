#include "selfdrive/ui/qt/onroad/glb_hud.h"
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
const QColor CT_GREEN(0, 203, 0, 255);
const QColor CT_OCHRE(218, 111, 37, 255);
inline QColor blackA(int a) { return QColor(0, 0, 0, a); }
inline QColor greenA(int a) { return QColor(0, 203, 0, a); }
inline QColor orangeA(int a) { return QColor(255, 175, 3, a); }
inline QColor redA(int a) { return QColor(201, 34, 49, a); }
inline QColor yellowA(int a) { return QColor(218, 202, 37, a); }
inline QColor blueA(int a) { return QColor(0, 0, 255, a); }
inline QColor greyA(int a) { return QColor(191, 191, 191, a); }
inline QColor whiteA(int a) { return QColor(255, 255, 255, a); }

constexpr int HEADER_H = 420;  // g_blinker header_h

// g_blinker configFont(p, "Open Sans", size, style)
void glbFont(QPainter &p, int size, const char *style) {
  QFont f("Open Sans");
  f.setPixelSize(size);
  f.setStyleName(style);
  p.setFont(f);
}

void ctRect(QPainter &p, const QRect &r, const QColor &fill, int corner, int border_width = 0,
            const QColor &border_color = QColor(255, 255, 255, 255)) {
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  if (border_width > 0) p.setPen(QPen(border_color, border_width));
  else                  p.setPen(Qt::NoPen);
  p.setBrush(QBrush(fill));
  p.drawRoundedRect(r, corner, corner);
  p.restore();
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
// Here naviData, else what the planner's nav limiter (s20/navi/planner_hook.py) writes to /dev/shm/s20navi_ctrl.json
// four times a second: source cam / section / boost / bump, dist, limit, rear, rear_hold, section_avg, road_limit_kph,
// apply_kph / apply_source (what the speed is held to and why). Read at most 4 times a second.
struct NaviCtrl {
  bool fresh = false;
  QString source;
  int dist = 0, limit = 0, road_limit = 0, section_avg = 0;
  bool rear = false, rear_hold = false;
  float apply_kph = 0.f;
  QString apply_source;
};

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

// DH B-CAN blinker ESP32 status (s20/glb/bcan_blinker.py writes it every 0.5 s). Nothing when the feature is off or it
// stopped (3 s). link: 0 no ESP32, 1 no B-CAN, 2 ready, 3 bus error. A one-touch request's result shows for 3 s.
struct BcanBlinkerStatus {
  bool valid = false;
  int link = 0;
  int rssi = 0;
  bool event = false;
  bool ok = false;
  QString dir, why;
};

BcanBlinkerStatus readBcanBlinkerStatus() {
  static BcanBlinkerStatus cached;
  static uint64_t last_read = 0;
  const uint64_t now = millis_since_boot();
  if (last_read != 0 && now - last_read < 500) return cached;
  last_read = now;

  cached = BcanBlinkerStatus();
  QFile f("/dev/shm/dh_bcan_blinker.json");
  if (!f.open(QIODevice::ReadOnly)) return cached;
  const QJsonDocument doc = QJsonDocument::fromJson(f.read(4096));
  if (!doc.isObject()) return cached;
  const QJsonObject o = doc.object();
  const double wall = (double)QDateTime::currentMSecsSinceEpoch() / 1000.0;
  const double ts = o.value("wall").toDouble(-1.0);
  if (ts < 0.0 || wall - ts < 0.0 || wall - ts > 3.0) return cached;
  cached.valid = true;
  cached.link = o.value("link").toInt(0);
  cached.rssi = o.value("rssi").toInt(0);
  const QJsonObject ev = o.value("event").toObject();
  const double ev_ts = ev.value("wall").toDouble(-1.0);
  if (ev_ts >= 0.0 && wall - ev_ts >= 0.0 && wall - ev_ts <= 3.0) {
    cached.event = true;
    cached.ok = ev.value("ok").toBool(false);
    cached.dir = ev.value("dir").toString();
    cached.why = ev.value("why").toString();
  }
  return cached;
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
  drawSpeedLimit(p);
  drawInfoLine(p);
  drawTrafficLight(p, width() / 2, 16);  // the nav / camera / driving model's traffic light, top middle
  // bottom tuning line (TP / LTP / AO / SAD / LAD): left out on request; its steering mode dot is in the left HUD
  // panel (drawMainHud), at the bottom middle when that panel is off
  if (!show_left_hud) drawSteerModeDot(p, QPoint(width() / 2, height() - 38));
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

  // the path as two bands (0-45 % and 55-100 % of its width) coloured by state (g_blinker ShowPathStatusColor, on)
  const SubMaster &sm = *(uiState()->sm);
  QColor path_color = QColor(0, 153, 0, 120);  // engaged, no lead
  if (!show_path_status_color) {
    path_color = QColor::fromHslF(197 / 360., 1.0, 0.55, 0.7);  // g_blinker with the status colour off
  } else if (!uiState()->engaged()) {
    path_color = QColor(0, 0, 0, 120);
  } else {
    const auto lead = sm["radarState"].getRadarState().getLeadOne();
    const auto accels = sm["longitudinalPlan"].getLongitudinalPlan().getAccels();
    const float accel = accels.size() > 0 ? accels[0] : 0.0f;
    if (lead.getStatus()) {
      if (std::abs(accel) < 0.5f) path_color = QColor(255, 255, 0, 120);  // steady
      else if (accel >= 0.5f)     path_color = QColor(255, 153, 0, 120);  // accelerating
      else                        path_color = QColor(255, 0, 0, 120);    // decelerating
    }
  }
  painter.setBrush(path_color);

  const QPolygonF &track = model.track;
  const int track_count = track.size();
  const int half = track_count / 2;
  if (half >= 2 && track_count % 2 == 0) {
    // track: right edge far -> near, then left edge near -> far; pair the sides by distance
    QPolygonF left_path(track_count), right_path(track_count);
    for (int i = 0; i < half; ++i) {
      const QPointF &left = track[half + i];
      const QPointF &right = track[half - 1 - i];
      left_path[i] = left;
      left_path[track_count - 1 - i] = left + (right - left) * 0.45;
      right_path[i] = left + (right - left) * 0.55;
      right_path[track_count - 1 - i] = right;
    }
    painter.drawPolygon(left_path);
    painter.drawPolygon(right_path);
  } else {
    painter.drawPolygon(track);
  }

  painter.restore();
}

// lead frame width limits (a close lead does not cover the screen)
#define LEAD_BOX_MIN_W 180.0f
#define LEAD_BOX_MAX_W 320.0f

void GlbHudRenderer::drawLead(QPainter &p, const GlbModelData &model) {
  p.save();
  p.setRenderHint(QPainter::Antialiasing);

  const bool is_metric = uiState()->scene.is_metric;
  const float m_to_disp = is_metric ? 1.0f : 3.28084f;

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

    // two distances: radar left, vision right
    const int dy = (int)ly + 60;
    if (model.lead_radar_dist > 0.0f) {
      const QRect tag((int)(cx - 80 - 45), dy - 35, 90, 42);
      ctRect(p, tag, QColor(255, 175, 3, 255), 15);
      ctTextIn(p, tag, QString::number(model.lead_radar_dist * m_to_disp, 'f', 1), 40, QColor(255, 255, 255, 255));
    }
    if (model.lead_vision_dist > 0.0f) {
      const QRect tag((int)(cx + 80 - 45), dy - 35, 90, 42);
      ctRect(p, tag, QColor(0, 0, 255, 255), 15);
      ctTextIn(p, tag, QString::number(model.lead_vision_dist * m_to_disp, 'f', 1), 40, QColor(255, 255, 255, 255));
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
// g_blinker's MAP mode (the nav app's map above this panel) is not drawn.
void GlbHudRenderer::drawNaviPanel(QPainter &p) {
  navi_panel_rect = QRect();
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
  if (!show_navi_panel || !navi_fresh || !route_active) return;

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);

  const qreal ui_scale = std::min(width() / 1920.0, height() / 1080.0);
  const int right_margin = qRound(10 * ui_scale);
  const int bottom_margin = qRound(5 * ui_scale);
  const int panel_w = qRound(500 * ui_scale);
  const int compact_h = qRound(320 * ui_scale);
  const QRect compact_box(width() - right_margin - panel_w, height() - bottom_margin - compact_h, panel_w, compact_h);
  navi_panel_rect = compact_box;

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

  p.restore();
}

void GlbHudRenderer::drawMainHud(QPainter &p) {
  if (!show_left_hud) return;  // g_blinker LEFT HUD PANEL off
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);
  p.setOpacity(1.0);

  UIState *s = uiState();
  const SubMaster &sm = *(s->sm);
  const auto car_state = sm["carState"].getCarState();
  const auto ex_state = car_state.getExState();
  const auto long_plan = sm["longitudinalPlan"].getLongitudinalPlan();

  const bool is_metric = s->scene.is_metric;
  const float ms_to_disp = is_metric ? MS_TO_KPH : MS_TO_MPH;
  const float kph_to_disp = is_metric ? 1.0f : KM_TO_MILE;

  const int x = 140;
  const int y = height() - 500;
  const int bx = x;
  const int by = y + 270;

  // speed camera / section / bump
  const SpeedCamera cam = speedCamera(sm);
  const bool bump_detected = cam.cam_type == 22 && cam.cam_dist > 0;
  const bool cam_detected = (!bump_detected && cam.cam_limit > 0 && cam.cam_dist > 0) ||
                            (cam.sec_limit > 0 && cam.sec_dist > 0);

  // panel
  ctRect(p, QRect(bx - 120, by - 270, 475, 495), blackA(90), 30, 2, CT_WHITE);

  // current speed
  const float v_ego_disp = std::max(0.0f, (float)car_state.getVEgoCluster()) * ms_to_disp;
  ctText(p, bx, by + 50, QString::number((int)(v_ego_disp + 0.5f)), 120, CT_WHITE, true, true);
  if (!ic_speed_bg.isNull()) {
    p.setOpacity(1.0);
    p.drawPixmap(QRect(bx - 100, by - 60, 350, 150), ic_speed_bg);
  }

  // set speed (g_blinker: sccSmoother.cruiseMaxSpeed while openpilot is engaged; here carState.exState.cruiseMaxSpeed,
  // vCruiseCluster when the car port leaves it 0, and selfdriveState.enabled)
  float cruise_max = ex_state.getCruiseMaxSpeed();
  if (cruise_max <= 0.f) cruise_max = car_state.getVCruiseCluster();
  const bool is_cruise_set = s->engaged() && cruise_max >= 10.0f && cruise_max < 255.0f;
  const QString cruise_str = is_cruise_set ? QString::number((int)(cruise_max * kph_to_disp + 0.5f)) : QString("--");
  ctText(p, bx + 170, by + 20, cruise_str, 60, CT_GREEN, true, true);

  // the steering mode dot, between the temperatures and the set speed (on request)
  drawSteerModeDot(p, QPoint(bx + 120, by - 95));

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
    const float apply_max = ex_state.getApplyMaxSpeed();
    if (is_cruise_set && apply_max > 0 && std::abs(apply_max - cruise_max) > 0.5f) {
      show_speed = apply_max;
    }
  }
  if (show_speed > 0.0f) {
    ctText(p, bx + 250, by - 50, QString::number((int)(show_speed * kph_to_disp + 0.5f)), 50, CT_OCHRE, true, true);
    if (!apply_source.isEmpty()) {
      ctText(p, bx + 250, by - 100, apply_source, 30, CT_OCHRE, true, true);
    }
  }

  // the distance button's gap in g_blinker's driving mode box, as the HUD shows it (its colours): 1 FAST red,
  // 2 NORM grey, 3 ECO green, 4 SAFE orange (s20/controls/cruise_gap.py)
  {
    int g = car_state.getCruiseState().getLeadDistanceBars();
    if (g <= 0 || g > 4) g = 4;
    static const char *names[] = {"FAST", "NORM", "ECO", "SAFE"};
    const QColor colors[] = {redA(210), greyA(210), greenA(210), orangeA(210)};
    const int dx = bx - 50;
    const int dy = by + 175;
    const QRect mode_box(dx - 55, dy - 38, 110, 48);
    ctRect(p, mode_box, colors[g - 1], 15, 2, CT_WHITE);
    ctTextIn(p, mode_box, QString::fromUtf8(names[g - 1]), 32, CT_WHITE);
  }

  // gap bars (g_blinker controlsState.longCruiseGap 1..4): the car's set gap (cruiseState.leadDistanceBars), else the
  // personality's (aggressive 1, standard 2, relaxed 3)
  int gap = car_state.getCruiseState().getLeadDistanceBars();
  if (gap <= 0) gap = (int)sm["selfdriveState"].getSelfdriveState().getPersonality() + 1;
  {
    const int dx = bx + 270;
    const int dy = by + 185;
    const float ddy = 80 / 4.0f;
    for (int i = 0; i < gap && i < 4; i++) {
      ctRect(p, QRect(dx, (int)(dy - ddy * (i + 1) + 2), 70, (int)ddy - 2), greenA(210), 4, 3, CT_WHITE);
    }
  }

  // gear (in D the gear step, as g_blinker)
  {
    QString gear_str = "M";
    switch (car_state.getGearShifter()) {
      case cereal::CarState::GearShifter::UNKNOWN: gear_str = "U"; break;
      case cereal::CarState::GearShifter::PARK:    gear_str = "P"; break;
      case cereal::CarState::GearShifter::DRIVE:  // g_blinker: the gear step in D
        gear_str = car_state.getExState().getGearStep() > 0 ? QString::number(car_state.getExState().getGearStep()) : "D";
        break;
      case cereal::CarState::GearShifter::NEUTRAL: gear_str = "N"; break;
      case cereal::CarState::GearShifter::REVERSE: gear_str = "R"; break;
      case cereal::CarState::GearShifter::SPORT:   gear_str = "S"; break;
      case cereal::CarState::GearShifter::LOW:     gear_str = "L"; break;
      case cereal::CarState::GearShifter::BRAKE:   gear_str = "B"; break;
      case cereal::CarState::GearShifter::ECO:     gear_str = "E"; break;
      default: gear_str = "M"; break;
    }
    const int dx = bx + 305;
    const int dy = by + 60;
    const QRect gear_box(dx - 35, dy - 70, 70, 80);
    ctRect(p, gear_box, greenA(210), 15, 3, CT_WHITE);
    ctTextIn(p, gear_box, gear_str, 70, CT_WHITE);

    // a new gear pops up
    if (!gear_str_last.isEmpty() && gear_str_last != gear_str) {
      textAnimStart(gear_box.center().x(), gear_box.bottom(), gear_str, 70, CT_WHITE, show_gear_animation != 0);
    }
    gear_str_last = gear_str;
  }

  // what the speed follows (g_blinker longitudinalPlan.e2eReason ACC / SIG / VIS / GO / E2E / FCW): this ROM's
  // longitudinalPlan.longitudinalPlanSource while openpilot does the speed (carControl.longActive), FCW on fcw
  {
    const int dx = bx + 200;
    const int dy = by + 175;
    const QRect reason_box(dx - 55, dy - 38, 110, 48);
    QString reason_text = "OFF";
    QColor reason_color = greyA(150);
    if (long_plan.getFcw()) {
      reason_text = "FCW"; reason_color = redA(230);
    } else if (sm["carControl"].getCarControl().getLongActive()) {
      switch (long_plan.getLongitudinalPlanSource()) {
        case cereal::LongitudinalPlan::LongitudinalPlanSource::CRUISE:
          reason_text = "ACC"; reason_color = greyA(210); break;
        case cereal::LongitudinalPlan::LongitudinalPlanSource::E2E:
          reason_text = "E2E"; reason_color = orangeA(210); break;
        default:
          reason_text = "LEAD"; reason_color = blueA(210); break;
      }
    }
    ctRect(p, reason_box, reason_color, 15, 2);
    ctTextIn(p, reason_box, reason_text, reason_text.size() > 3 ? 32 : 40, CT_WHITE);
  }

  // LIMIT / CAM
  {
    const int dx = bx + 75;
    const int dy = by + 175;
    int disp_speed = 0;
    QColor limit_color;
    QColor limit_text_color = CT_WHITE;

    if (bump_detected) {
      disp_speed = (int)(bump_speed * kph_to_disp + 0.5f);
      limit_color = yellowA(210);
      limit_text_color = blackA(230);
      ctText(p, dx, dy - 45, "BUMP", 30, CT_WHITE, true);
    } else if (cam_detected) {
      const int limit = (cam.cam_dist > 0) ? cam.cam_limit : cam.sec_limit;
      disp_speed = (int)(limit * kph_to_disp + 0.5f);
      limit_color = (blink_timer <= 8) ? redA(210) : yellowA(210);
      const QString cam_label = (cam.cam_dist > 0 && cam.cam_rear)
          ? QString::fromUtf8(cam.cam_rear_hold ? "후면유지" : "후면")
          : (cam.cam_dist > 0 ? QString("CAM") : QString::fromUtf8("구간"));
      ctText(p, dx, dy - 45, cam_label, 30, CT_WHITE, true);
    } else {
      int limit = cam.road_limit;
      if (limit <= 0 && navi_speed_limit > 0 && navi_updated_at != 0 &&
          QDateTime::currentMSecsSinceEpoch() - (qint64)navi_updated_at <= 35000) {
        limit = navi_speed_limit;  // the nav app's road limit while guiding
      }
      if (limit <= 0) limit = ex_state.getNavSpeedLimit();  // the car's own navigation
      disp_speed = (int)(limit * kph_to_disp + 0.5f);
      const bool over = (car_state.getVEgoCluster() * 3.6f > limit + 2) && limit > 0;
      limit_color = over ? redA(210) : whiteA(210);
      if (!over) limit_text_color = blackA(230);  // black on the white box
      ctText(p, dx, dy - 45, "LIMIT", 30, CT_WHITE, true);
    }
    const QRect limit_box(dx - 55, dy - 38, 110, 48);
    ctRect(p, limit_box, limit_color, 15, 2);
    ctTextIn(p, limit_box, QString::number(disp_speed), 40, limit_text_color);
  }

  // CPU temperature / tyre pressures / CPU load
  drawDeviceState(p);

  p.restore();
}

void GlbHudRenderer::drawDeviceState(QPainter &p) {
  const int bx = 140;
  const int by = height() - 230;
  const QRect cache_rect(20, by - 245, 470, 110);

  drawCached(p, device_state_cache, device_state_last_render, cache_rect, [&](QPainter &panel) {
    const SubMaster &sm = *(uiState()->sm);
    const auto device_state = sm["deviceState"].getDeviceState();
    const auto car_state = sm["carState"].getCarState();
    float cpu_temp = 0.f;
    const auto cpu_temp_c = device_state.getCpuTempC();
    if (std::size(cpu_temp_c) > 0) {
      for (int i = 0; i < (int)std::size(cpu_temp_c); ++i) cpu_temp += cpu_temp_c[i];
      cpu_temp /= (float)std::size(cpu_temp_c);
    }
    // right box: the GPU temperature instead of g_blinker's CPU load (the GPU runs the driving model); the zones' hottest
    float gpu_temp = 0.f;
    for (float t : device_state.getGpuTempC()) gpu_temp = std::max(gpu_temp, t);

    int dx = bx - 35;
    const int dy = by - 200;
    const QColor box = greenA(190);

    QRect ds_box(dx - 65, dy - 38, 130, 90);
    ctRect(panel, ds_box, (cpu_temp > 80 && blink_timer <= 8) ? redA(255) : box, 15, 2);
    ctTextIn(panel, QRect(ds_box.x(), ds_box.y(), ds_box.width(), 34), "CPU", 25, CT_WHITE);
    ctTextIn(panel, QRect(ds_box.x(), ds_box.y() + 34, ds_box.width(), 56),
             QString::number((int)std::round(cpu_temp)) + QString::fromUtf8("°C"), 40, CT_WHITE);

    // tyre pressures (g_blinker carState.tpms; here carState.exState.tpms), psi
    dx += 150;
    ds_box.moveLeft(dx - 65);
    const auto tpms = car_state.getExState().getTpms();
    const std::array<float, 4> pressures = {tpms.getFl(), tpms.getFr(), tpms.getRl(), tpms.getRr()};
    ctRect(panel, ds_box, blackA(220), 15, 2, whiteA(170));

    panel.save();
    panel.setPen(QPen(whiteA(120), 1));
    panel.drawLine(ds_box.center().x(), ds_box.top() + 3, ds_box.center().x(), ds_box.bottom() - 3);
    panel.drawLine(ds_box.left() + 3, ds_box.center().y(), ds_box.right() - 3, ds_box.center().y());
    panel.restore();

    const int cell_w = ds_box.width() / 2;
    const int cell_h = ds_box.height() / 2;
    const std::array<QRect, 4> cells = {
      QRect(ds_box.left(), ds_box.top(), cell_w, cell_h),
      QRect(ds_box.left() + cell_w, ds_box.top(), ds_box.width() - cell_w, cell_h),
      QRect(ds_box.left(), ds_box.top() + cell_h, cell_w, ds_box.height() - cell_h),
      QRect(ds_box.left() + cell_w, ds_box.top() + cell_h, ds_box.width() - cell_w, ds_box.height() - cell_h)
    };
    for (int i = 0; i < 4; ++i) {
      QString pressure = tpmsText(pressures[i]);
      if (pressure.isEmpty()) pressure = "--";
      ctTextIn(panel, cells[i], pressure, 40, tpmsColor(pressures[i]), true);
    }

    dx += 150;
    ds_box.moveLeft(dx - 65);
    ctRect(panel, ds_box, (gpu_temp > 80 && blink_timer <= 8) ? redA(255) : box, 15, 2);
    ctTextIn(panel, QRect(ds_box.x(), ds_box.y(), ds_box.width(), 34), "GPU", 25, CT_WHITE);
    ctTextIn(panel, QRect(ds_box.x(), ds_box.y() + 34, ds_box.width(), 56),
             gpu_temp > 0.f ? QString::number((int)std::round(gpu_temp)) + QString::fromUtf8("\u00B0C") : QString("--"),
             40, CT_WHITE);
  });
}

// top left: the speed camera / section sign or the speed bump picture, with the distance under it
void GlbHudRenderer::drawSpeedLimit(QPainter &p) {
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

  if (bump_detected) {
    const int icon_size = 154;
    const int x = 30;
    const int y = 270;
    const int icon_width = 123;
    const QRect icon_rect(x + (icon_size - icon_width) / 2, y, icon_width, icon_size);

    if (!ic_speed_bump.isNull()) {
      p.drawPixmap(icon_rect, ic_speed_bump, ic_speed_bump.rect());
    } else {
      glbFont(p, 38, "Bold");
      p.setPen(QColor(255, 210, 0, 255));
      p.drawText(QRect(x, y, icon_size, icon_size), Qt::AlignCenter, "BUMP");
    }

    QString str_left_dist;
    if (left_dist >= 1000) str_left_dist = QString::number(left_dist / 1000.f, 'f', 1) + "km";
    else if (left_dist > 0) str_left_dist = QString::number(left_dist) + "m";

    if (!str_left_dist.isEmpty()) {
      glbFont(p, 48, "Bold");
      p.setPen(QColor(255, 255, 255, 230));
      p.drawText(QRect(x - 24, y + icon_size + 2, icon_size + 48, 60), Qt::AlignCenter, str_left_dist);
    }
  } else if (limit_speed > 10 && limit_speed < 130) {
    const int radius_ = 154;
    const int x = 30;
    const int y = 270;

    p.setPen(Qt::NoPen);
    p.setBrush(QBrush(QColor(255, 0, 0, 255)));
    QRect rect = QRect(x, y, radius_, radius_);
    p.drawEllipse(rect);

    p.setBrush(QBrush(QColor(255, 255, 255, 255)));
    const int tickness = 11;
    rect.adjust(tickness, tickness, -tickness, -tickness);
    p.drawEllipse(rect);

    const QString str_limit_speed = QString::number(limit_speed);
    QString str_left_dist;
    if (left_dist >= 1000) str_left_dist = QString::number(left_dist / 1000.f, 'f', 1) + "km";
    else if (left_dist > 0) str_left_dist = QString::number(left_dist) + "m";
    // a rear camera: "후면 273m" coming up, "후면유지 120m" (the hold left) after it
    if (cam.cam_rear && left_dist > 0 && left_dist == cam.cam_dist)
      str_left_dist = QString::fromUtf8(cam.cam_rear_hold ? "후면유지 " : "후면 ") + str_left_dist;
    // section enforcement: "구간 1.2km", under it the average so far (red over the limit)
    if (section_shown && left_dist > 0) str_left_dist = QString::fromUtf8("구간 ") + str_left_dist;

    glbFont(p, 64, "Bold");
    p.setPen(QColor(0, 0, 0, 230));
    p.drawText(rect, Qt::AlignCenter, str_limit_speed);

    if (str_left_dist.length() > 0) {
      const bool long_label = cam.cam_rear || section_shown;
      glbFont(p, long_label ? 34 : 48, "Bold");
      rect.translate(0, radius_ / 2 + 36);
      rect.adjust(long_label ? -30 : -24, 0, long_label ? 60 : 24, 0);
      p.setPen(QColor(255, 255, 255, 230));
      p.drawText(rect, Qt::AlignCenter, str_left_dist);
      if (section_shown && cam.sec_avg > 0) {
        rect.translate(0, 44);
        p.setPen(cam.sec_avg > cam.sec_limit ? QColor(255, 60, 60, 255) : QColor(255, 255, 255, 230));
        p.drawText(rect, Qt::AlignCenter, QString::fromUtf8("평균 %1").arg(cam.sec_avg));
      }
    }
  }

  p.restore();
}

void GlbHudRenderer::drawInfoLine(QPainter &p) {
  drawCached(p, info_cache, info_last_render, QRect(0, 0, width(), 72), [&](QPainter &cp) { drawInfoLineContent(cp); });
}

// top line: the device's address and the SCC bus on the left, the steering tune on the right
void GlbHudRenderer::drawInfoLineContent(QPainter &p) {
  p.save();

  const SubMaster &sm = *(uiState()->sm);
  const auto car_params = sm["carParams"].getCarParams();
  const auto live_params = sm["liveParameters"].getLiveParameters();
  const auto torque_state = sm["controlsState"].getControlsState().getLateralControlState().getTorqueState();

  QString ip_head = deviceAddress();
  if (ip_head.isEmpty()) ip_head = "--";

  const int scc_bus = (int)car_params.getSccBus();
  const QString scc_num = (scc_bus < 0) ? QString("none") : QString::number(scc_bus);

  // LT: torque lat accel factor / friction controlsd uses; SR: the steer ratio controlsd applies (carControl) / paramsd's
  QString right_str;
  right_str.sprintf("LT(%.2f/%.3f)  SR(%.2f/%.2f)", torque_state.getLatAccelFactor(), torque_state.getFriction(),
                    sm["carControl"].getCarControl().getSteerRatio(), live_params.getSteerRatio());

  glbFont(p, 34, "Regular");
  const QRect line(35, 12, width() - 55, 48);

  p.setPen(QColor(0xff, 0xff, 0xff, 200));
  p.drawText(line, Qt::AlignRight | Qt::AlignVCenter, right_str);

  const QFontMetrics fm_r(p.font());
  int cap = fm_r.capHeight();
  if (cap <= 0) cap = (int)(fm_r.ascent() * 0.72f);
  const int base_y = line.center().y() + cap / 2;
  int tx = line.x();

  const QString name_part = ip_head + "  ";
  p.setPen(QColor(0xff, 0xff, 0xff, 200));
  p.drawText(tx, base_y, name_part);
  tx += fm_r.horizontalAdvance(name_part);

  // "SCC" white and bold
  glbFont(p, 34, "Bold");
  const QFontMetrics fm_b(p.font());
  p.setPen(QColor(255, 255, 255, 255));
  p.drawText(tx, base_y, "SCC ");
  tx += fm_b.horizontalAdvance("SCC ");

  // the bus in a red badge
  const int num_w = fm_b.horizontalAdvance(scc_num);
  const QRect badge(tx, line.center().y() - 21, num_w + 22, 42);
  ctRect(p, badge, QColor(190, 0, 0, 255), 8);
  ctTextIn(p, badge, scc_num, 34, QColor(255, 255, 255, 255));
  tx = badge.right() + 24;

  // CPU (the cores' average) and GPU load in %, deviceState from hardwared; GPU "--" where the driver can't be read
  const auto device_state = sm["deviceState"].getDeviceState();
  const auto cpu_usage = device_state.getCpuUsagePercent();
  int cpu = 0;
  if (std::size(cpu_usage) > 0) {
    for (int i = 0; i < (int)std::size(cpu_usage); ++i) cpu += cpu_usage[i];
    cpu = (int)std::round((float)cpu / (float)std::size(cpu_usage));
  }
  const int gpu = device_state.getGpuUsagePercent();
  const QString load = QString("CPU %1%  GPU %2").arg(cpu).arg(gpu >= 0 ? QString::number(gpu) + "%" : QString("--"));
  glbFont(p, 34, "Regular");
  p.setPen(QColor(0xff, 0xff, 0xff, 200));
  p.drawText(tx, base_y, load);

  p.restore();
}

void GlbHudRenderer::drawBottomLine(QPainter &p) {
  const int cache_y = std::max(0, height() - 72);
  drawCached(p, bottom_cache, bottom_last_render, QRect(0, cache_y, width(), height() - cache_y),
             [&](QPainter &cp) { drawBottomLineContent(cp); });
}

// bottom line: g_blinker's lateral debug text (lateralPlan.latDebugText) is not on this ROM; the tuning values this
// ROM showed at the bottom (TP torque state, LTP torqued's raw values, AO angle offset, SAD steer delay,
// LAD long actuator delay) take its place, shrunk to fit like it. The dot left of it: lane lines (blue) or laneless
// (yellow), lateralPlan.useLaneLines.
void GlbHudRenderer::drawBottomLineContent(QPainter &p) {
  p.save();

  const SubMaster &sm = *(uiState()->sm);
  const auto live_params = sm["liveParameters"].getLiveParameters();
  const auto live_torque_params = sm["liveTorqueParameters"].getLiveTorqueParameters();
  const auto torque_state = sm["controlsState"].getControlsState().getLateralControlState().getTorqueState();
  const auto ex_state = sm["carState"].getCarState().getExState();
  const auto live_delay = sm["liveDelay"].getLiveDelay();

  const QString lat_debug = QString::asprintf("TP %.2f/%.2f  LTP %.2f/%.2f  AO %.2f/%.2f  SAD %.2f  LAD %.2f",
      torque_state.getLatAccelFactor(), torque_state.getFriction(),
      live_torque_params.getLatAccelFactorRaw(), live_torque_params.getFrictionCoefficientRaw(),
      live_params.getAngleOffsetDeg(), live_params.getAngleOffsetAverageDeg(),
      live_delay.getLateralDelay(), ex_state.getLongActuatorDelay());

  const int line_y = height() - 62;
  const int line_h = 48;
  const int right_limit = width() - 240;
  const int left_limit = 240;
  const int avail = right_limit - left_limit;

  if (avail > 100) {
    if (lat_debug != bottom_font_text || avail != bottom_font_width) {
      bottom_font_text = lat_debug;
      bottom_font_width = avail;
      bottom_font_size = 34;
      for (; bottom_font_size > 22; bottom_font_size -= 2) {
        glbFont(p, bottom_font_size, "Regular");
        if (QFontMetrics(p.font()).boundingRect(lat_debug).width() <= avail) break;
      }
    }
    glbFont(p, bottom_font_size, "Regular");
    p.setPen(QColor(0xff, 0xff, 0xff, 200));
    p.drawText(QRect(left_limit, line_y, avail, line_h), Qt::AlignHCenter | Qt::AlignVCenter, lat_debug);

    const bool laneless = !sm["lateralPlan"].getLateralPlan().getUseLaneLines();
    const int text_w = QFontMetrics(p.font()).boundingRect(lat_debug).width();
    const int dot_r = 9;
    const int dot_cx = left_limit + avail / 2 - text_w / 2 - dot_r - 12;
    if (dot_cx - dot_r >= left_limit - 40) {
      p.setPen(Qt::NoPen);
      p.setBrush(laneless ? QColor(0xf5, 0xc2, 0x2b) : QColor(0x2b, 0x8c, 0xf5));
      p.drawEllipse(QPoint(dot_cx, line_y + line_h / 2), dot_r, dot_r);
      p.setBrush(Qt::NoBrush);
    }
  }

  p.restore();
}

// the time and date, local time, always shown
// the steering mode dot (it was left of the bottom tuning line): what steers now, lane lines blue, e2e
// yellow. Lane lines mode (lateralPlan.useLaneLines) is always blue; auto is blue while the lane centre pull trusts the
// lines at least half (modelV2.blendfulTrust), else yellow
void GlbHudRenderer::drawSteerModeDot(QPainter &p, const QPoint &c) {
  const SubMaster &sm = *(uiState()->sm);
  const bool lane_lines = sm["lateralPlan"].getLateralPlan().getUseLaneLines() ||
                          (steer_mode == 2 && sm["modelV2"].getModelV2().getBlendfulTrust() >= 0.5f);
  const QColor color = lane_lines ? QColor(0x2b, 0x8c, 0xf5) : QColor(0xf5, 0xc2, 0x2b);
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  const int r = 15;
  p.setPen(QPen(QColor(0, 0, 0, 120), 2));
  p.setBrush(color);
  p.drawEllipse(c, r, r);
  p.restore();
}

void GlbHudRenderer::drawBottomIcons(QPainter &p) {
  p.save();
  const int dt_x = 170;
  const int dt_y = 185;
  const QDateTime now = QDateTime::currentDateTime();

  p.setOpacity(1.0);
  // GC pilot: a tap on the clock starts / stops the screen recording (onroad_home.cc); it blinks red while recording
  const ScreenRecoder *rec = ScreenRecoder::instance;
  const bool rec_red = rec != nullptr && rec->isRecording() && rec->blinkOn();
  ctText(p, dt_x, dt_y, now.toString("HH:mm"), 100, rec_red ? QColor(255, 40, 40, 255) : QColor(255, 255, 255, 255), true, true);

  static const char *weekdays_ko[] = {"일", "월", "화", "수", "목", "금", "토"};
  const int wday = now.date().dayOfWeek() % 7;  // Qt: 1 Mon ... 7 Sun -> 0 Sun ... 6 Sat
  const QString date_str = now.toString("MM-dd") + "(" + QString::fromUtf8(weekdays_ko[wday]) + ")";
  ctText(p, dt_x, dt_y + 70, date_str, 60, QColor(255, 255, 255, 255), true, true);

  // GC pilot: the recorder's message for 2.5 s after a tap on the clock, right of the clock (under it is the camera sign)
  const QString rec_msg = rec != nullptr ? rec->message() : QString();
  if (!rec_msg.isEmpty()) {
    glbFont(p, 42, "Bold");
    const int w = p.fontMetrics().horizontalAdvance(rec_msg) + 40;
    const QRect box(dt_x + 190, dt_y - 60, w, 64);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, 170));
    p.drawRoundedRect(box, 32, 32);
    ctTextIn(p, box, rec_msg, 42, rec->isRecording() ? QColor(255, 80, 80) : QColor(255, 255, 255));
  }
  p.restore();
}

// DH B-CAN blinker ESP32 state, right above the bottom-right info line (above the navi panel when that is shown)
void GlbHudRenderer::drawBcanBlinker(QPainter &p) {
  const BcanBlinkerStatus st = readBcanBlinkerStatus();
  if (!st.valid) return;
  // linked and nothing asked: no pill on this screen (the HUD still shows the link); requests and faults still show
  if (st.link == 2 && !st.event) return;

  const QColor dot = st.link == 2 ? QColor(70, 220, 120) : st.link == 3 ? QColor(255, 80, 80)
                   : st.link == 1 ? QColor(255, 190, 60) : QColor(150, 150, 150);
  const QColor edge = st.event ? (st.ok ? QColor(80, 200, 255) : QColor(255, 170, 60)) : dot;
  QString label;
  if (st.event) {
    const QString side = st.dir == "L" ? QString::fromUtf8("깜빡이 좌") : QString::fromUtf8("깜빡이 우");
    label = st.ok ? side + QString::fromUtf8(" 켬")
                  : side + (st.why.isEmpty() ? QString::fromUtf8(" 실패") : QString::fromUtf8(" · ") + st.why);
  } else if (st.link == 2) {
    label = st.rssi < 0 ? QString::fromUtf8("깜빡이 연결됨 %1dBm").arg(st.rssi) : QString::fromUtf8("깜빡이 연결됨");
  } else if (st.link == 1) {
    label = QString::fromUtf8("깜빡이 B-CAN 없음");
  } else if (st.link == 3) {
    label = QString::fromUtf8("깜빡이 버스 오류");
  } else {
    label = QString::fromUtf8("깜빡이 연결 안 됨");
  }

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  glbFont(p, 30, "Regular");
  // 360 px as g_blinker, wider when the label needs it (the Korean fallback font is wider than the EON's)
  const int w = std::clamp(p.fontMetrics().horizontalAdvance(label) + 66, 360, 480), h = 46;
  QRect box(width() - w - 20, height() - 72 - h - 10, w, h);
  if (!navi_panel_rect.isEmpty() && box.intersects(navi_panel_rect)) {
    // above the navi panel, left of the screen recording button (190 px) at its right edge (onroad_home.cc)
    box.moveBottom(navi_panel_rect.top() - 10);
    box.moveRight(navi_panel_rect.right() - 190 - 20);
  }
  p.setPen(QPen(edge, 3));
  p.setBrush(QColor(0, 0, 0, 170));
  p.drawRoundedRect(box, h / 2, h / 2);
  p.setPen(Qt::NoPen);
  p.setBrush(dot);
  p.drawEllipse(QPoint(box.x() + 26, box.center().y()), 9, 9);
  glbFont(p, 30, "Regular");
  p.setPen(st.event ? edge : QColor(235, 235, 235));
  p.drawText(box.adjusted(48, 0, -16, 0), Qt::AlignLeft | Qt::AlignVCenter,
             p.fontMetrics().elidedText(label, Qt::ElideRight, box.width() - 64));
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
