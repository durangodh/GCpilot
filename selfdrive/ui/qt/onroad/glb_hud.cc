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
  // GC pilot: the driving model's name (selfdrive/modeld/driving_models.py keys)
  const std::string model = params.get("DrivingModelActive");
  kmodel_nav = model == "kmodel_nav";
  show_kmodel_map = paramInt(params, "ShowKModelMap", 1);
  driving_model = model == "default" ? "Scarab" : model == "kmodel_nav" ? "K-model Nav" :
                  model == "big" ? "Impala" : QString::fromStdString(model);
  big_model_state = params.get("BigModelState");
}

void GlbHudRenderer::drawModelMap(QPainter &p) {
  const uint64_t now = millis_since_boot();
  if (!kmodel_nav || !show_kmodel_map) {
    kmap_client.reset();
    kmap_received_at = 0;
    return;
  }
  // connect once a second; a server gone for 2 s (mapsd restarted) gets a new client
  if (kmap_client && kmap_client->is_connected() && kmap_received_at != 0 && now - kmap_received_at > 2000) {
    kmap_client.reset();
    kmap_received_at = 0;
  }
  if (!kmap_client) kmap_client = std::make_unique<VisionIpcClient>("mapsd", VISION_STREAM_MAP, true);
  if (!kmap_client->is_connected() && (kmap_connect_at == 0 || now - kmap_connect_at >= 1000)) {
    kmap_connect_at = now;
    if (kmap_client->connect(false)) kmap_received_at = now;
  }
  if (kmap_client->is_connected()) {
    VisionIpcBufExtra extra = {};
    VisionBuf *buf = kmap_client->recv(&extra, 0);
    if (buf != nullptr && buf->width == 256 && buf->height == 256) {
      const uint8_t *src = static_cast<const uint8_t *>(buf->addr);
      // shown in display colors only (the model's picture is unchanged): black -> dark background, the route's
      // gray (128) -> blue, the roads' white (255) -> light gray, the edges blended between them
      static const QVector<QRgb> kmap_colors = [] {
        QVector<QRgb> table(256);
        const int bg[3] = {22, 28, 40}, route[3] = {40, 140, 255}, road[3] = {150, 158, 170};
        for (int v = 0; v < 256; v++) {
          const bool low = v <= 128;
          const float t = low ? v / 128.f : (v - 128) / 127.f;
          const int *a = low ? bg : route, *b = low ? route : road;
          table[v] = qRgb(qRound(a[0] + (b[0] - a[0]) * t), qRound(a[1] + (b[1] - a[1]) * t), qRound(a[2] + (b[2] - a[2]) * t));
        }
        return table;
      }();
      kmap_image = QImage(src, buf->width, buf->height, buf->stride, QImage::Format_Indexed8).copy();
      kmap_image.setColorTable(kmap_colors);
      kmap_has_content = extra.timestamp_sof != 0 &&
                         std::any_of(src, src + buf->stride * buf->height, [](uint8_t v) { return v != 0; });
      kmap_received_at = now;
    }
  }
  // black (no key, no route or no position) or stale: nothing
  if (!kmap_has_content || kmap_image.isNull() || kmap_received_at == 0 || now - kmap_received_at > 2000) return;

  // the nav panel's geometry (drawNaviPanel): right-aligned with it, between the brand badge and its top, low in
  // that gap (just above the panel)
  const qreal ui_scale = std::min(width() / 1920.0, height() / 1080.0);
  const int right = width() - qRound(10 * ui_scale);
  const int panel_top = height() - qRound(5 * ui_scale) - qRound(320 * ui_scale);
  const int top_limit = 66 + (ic_brand.isNull() ? 0 : ic_brand.height());
  const int gap = qRound(16 * ui_scale);
  // as wide as the nav panel (500), square when it fits, else lower and cropped around the middle (never stretched)
  const int w = qRound(500 * ui_scale);
  const int h = std::min(w, panel_top - top_limit - 2 * gap);
  if (h < 120) return;
  const QRect box(right - w, panel_top - gap - h, w, h);
  const qreal src_h = kmap_image.height() * static_cast<qreal>(h) / w;
  const QRectF src(0, (kmap_image.height() - src_h) / 2.0, kmap_image.width(), src_h);
  const int radius = qRound(24 * ui_scale);

  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::SmoothPixmapTransform);
  QPainterPath clip;
  clip.addRoundedRect(QRectF(box), radius, radius);
  p.setClipPath(clip);
  p.drawImage(QRectF(box), kmap_image, src);
  // the ego (the renderer's arrow at (128, 192)) redrawn in yellow over its white one, a little larger to cover it
  const qreal sx = box.width() / src.width(), sy = box.height() / src.height();
  const QPointF ego(box.x() + 128 * sx, box.y() + (192 - src.y()) * sy);
  const qreal a = 1.3 * sx;
  const QPointF arrow[4] = {ego + QPointF(0, -9 * a), ego + QPointF(7 * a, 7 * a), ego + QPointF(0, 3 * a), ego + QPointF(-7 * a, 7 * a)};
  p.setPen(QPen(QColor(0, 0, 0, 220), std::max(1.0, 1.5 * ui_scale)));
  p.setBrush(QColor(255, 200, 0));
  p.drawPolygon(arrow, 4);
  p.setClipping(false);
  p.setPen(QPen(QColor(255, 255, 255, 220), std::max(1, qRound(2 * ui_scale))));
  p.setBrush(Qt::NoBrush);
  p.drawRoundedRect(box, radius, radius);
  p.restore();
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
  drawModelMap(p);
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
  painter.setBrush(path_color);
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

  // auto turn control badge (right of the title), from carrotMan.atcType (the reference's ATC, s20/navi/atc.py), in
  // the HUD app's order (s20/hud/remote_hud.py noo_fields, HudService nooEventText):
  //   the driver's wheel canceled it: grey  ATC ✕;  the turn steered or a lane change running toward the route:
  //   blue / green  ATC ◀ / ATC ▶;  slowing for the turn (speed only, steering and speed; under the set speed):
  //   orange  감속 25km/h, with the side when ATC steers ("좌 감속 25km/h");  else the turn or fork ahead: green
  const SubMaster &sm = *(uiState()->sm);
  if (atc_enabled && sm.alive("carrotMan")) {
    const auto cm = sm["carrotMan"].getCarrotMan();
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

  // K-model Nav turning for the route (GC pilot's own rule, not the reference's): steering on, the model's turn
  // desire for the route's side >= 0.5 within 100 m of the nav maneuver (navInstruction, the model's nav input;
  // a U-turn counts as left). Purple, below the ETA, the side as the arrow
  if (kmodel_nav && sm.alive("navInstruction") && sm["navInstruction"].getValid() && sm.alive("carControl") &&
      sm["carControl"].getCarControl().getLatActive()) {
    const auto ni = sm["navInstruction"].getNavInstruction();
    const QString modifier = QString::fromStdString(ni.getManeuverModifier());
    const int nav_side = (modifier.contains("left") || modifier.contains("uturn")) ? -1 : modifier.contains("right") ? 1 : 0;
    const auto desire_state = sm["modelV2"].getModelV2().getMeta().getDesireState();
    const float turn_prob = desire_state.size() > 2 ? (nav_side < 0 ? desire_state[1] : desire_state[2]) : 0.f;
    if (nav_side != 0 && ni.getManeuverDistance() >= 0.f && ni.getManeuverDistance() < 100.f && turn_prob >= 0.5f) {
      const QString nav_model_str = nav_side < 0 ? QString::fromUtf8("모델 회전 ◀") : QString::fromUtf8("모델 회전 ▶");
      glbFont(p, std::max(20, qRound(32 * ui_scale)), "Bold");
      const int pad = qRound(14 * ui_scale);
      const QRect pill(info_x, compact_box.y() + qRound(152 * ui_scale),
                       QFontMetrics(p.font()).horizontalAdvance(nav_model_str) + pad * 2, qRound(56 * ui_scale));
      p.setPen(Qt::NoPen);
      p.setBrush(QColor(120, 60, 210, 230));
      p.drawRoundedRect(pill, qRound(12 * ui_scale), qRound(12 * ui_scale));
      p.setPen(Qt::white);
      p.drawText(pill, Qt::AlignCenter, nav_model_str);
    }
  }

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

// fixed pseudo-random numbers (the same stroke every time)
struct BrushRand {
  uint32_t s;
  explicit BrushRand(uint32_t seed) : s(seed) {}
  qreal next() { s = s * 1664525u + 1013904223u; return (s >> 8) / qreal(1 << 24); }
  qreal range(qreal a, qreal b) { return a + (b - a) * next(); }
};

// smooth noise in [-1, 1] along t (a few random values joined smoothly)
struct BrushNoise {
  qreal v[17];
  explicit BrushNoise(BrushRand &r) { for (qreal &x : v) x = r.range(-1.0, 1.0); }
  qreal at(qreal t) const {
    const qreal f = std::clamp(t, 0.0, 1.0) * 16.0;
    const int i = std::min(15, int(f));
    const qreal u = f - i, s = u * u * (3.0 - 2.0 * u);
    return v[i] * (1.0 - s) + v[i + 1] * s;
  }
};

// a dry brush stroke from left to right (the shape of a stock "brush stroke" sample): a blunt start full of paint,
// the top half running dry first into thin streaks, the solid lower part narrowing to a point, the streaks going on
// past it to the far right
QImage brushImage(qreal w, qreal h, const QColor &col) {
  const qreal pad = h * 0.6;
  QImage img(QSize(int(w + 2 * pad), int(h * 1.6 + 2 * pad)), QImage::Format_ARGB32_Premultiplied);
  img.fill(Qt::transparent);
  const qreal x0 = pad, y0 = (img.height() - h) / 2.0 + h * 0.08;  // the stroke's top-left
  BrushRand rnd(20261214u);
  BrushNoise nt(rnd), nb(rnd);
  auto X = [&](qreal t) { return x0 + w * t; };
  auto top = [&](qreal t) { return y0 - h * 0.16 * t + h * 0.025 * nt.at(t); };             // rises a little to the right
  const qreal tip = 0.80;                                                                       // where the solid part ends
  auto bottom = [&](qreal t) {
    const qreal flat = y0 + h - h * 0.04 * t + h * 0.025 * nb.at(t);
    if (t < 0.5) return flat;
    const qreal u = (t - 0.5) / (tip - 0.5), tipy = top(tip) + h * 0.32;
    return flat + (tipy - flat) * (u * u * (3.0 - 2.0 * u));
  };

  QImage paint(img.size(), QImage::Format_ARGB32_Premultiplied);
  paint.fill(Qt::transparent);
  {
    QPainter q(&paint);
    q.setRenderHint(QPainter::Antialiasing);
    q.setPen(Qt::NoPen);
    q.setBrush(col);
    // the solid body with its blunt, stepped start
    const int N = 120;
    QPainterPath body;
    body.moveTo(X(0.0), top(0.0) + h * 0.04);
    for (int i = 0; i <= N; i++) { const qreal t = tip * i / N; body.lineTo(X(t), top(t) + h * rnd.range(-0.006, 0.006) * (1 + 2 * t)); }
    for (int i = N; i >= 0; i--) { const qreal t = tip * i / N; body.lineTo(X(t), bottom(t) + h * rnd.range(-0.006, 0.006) * (1 + 2 * t)); }
    body.lineTo(X(0.035), bottom(0.0));
    body.lineTo(X(0.031), top(0.0) + h * 0.80);
    body.lineTo(X(0.033), top(0.0) + h * 0.64);
    body.lineTo(X(0.012), top(0.0) + h * 0.60);
    body.lineTo(X(0.002), top(0.0) + h * 0.56);
    body.lineTo(X(0.004), top(0.0) + h * 0.30);
    body.closeSubpath();
    q.drawPath(body);

    // streaks past the solid part (upper band to the far right, a few under the point)
    auto streak = [&](qreal t0, qreal t1, qreal y_of_t_frac, qreal width, bool lower, bool broken) {
      QPainterPath s;
      const int M = 40;
      for (int i = 0; i <= M; i++) {
        const qreal t = t0 + (t1 - t0) * i / M;
        const qreal y = lower ? bottom(std::min(t, 0.5)) - h * y_of_t_frac - h * 0.10 * (t - t0)
                              : top(t) + h * y_of_t_frac * (1.0 - 0.35 * std::max(0.0, t - tip) / (1.0 - tip));
        i ? s.lineTo(X(t), y) : s.moveTo(X(t), y);
      }
      QLinearGradient g(X(t0), 0, X(t1), 0);
      QColor c0 = col, c1 = col; c1.setAlpha(0);
      g.setColorAt(0, c0); g.setColorAt(0.85, c0); g.setColorAt(1, c1);
      QPen pen(QBrush(g), width, Qt::SolidLine, Qt::FlatCap);
      if (broken) {  // one or two breaks along it (dashes in units of the width)
        const qreal d1 = rnd.range(25, 70), d2 = rnd.range(1.0, 4.0);
        pen.setDashPattern({d1, d2, d1 * rnd.range(0.5, 1.2), d2 * rnd.range(0.5, 2.0)});
      }
      q.setPen(pen); q.setBrush(Qt::NoBrush);
      q.drawPath(s);
    };
    for (int k = 0; k < 36; k++) {
      const qreal yf = rnd.range(0.02, 0.45);
      streak(rnd.range(0.45, 0.78), rnd.range(0.82, 1.0), yf, h * rnd.range(0.03, 0.075), false, rnd.next() < 0.5);
    }
    const qreal low_y[] = {0.05, 0.13, 0.24};
    for (int k = 0; k < 3; k++) {
      streak(rnd.range(0.5, 0.6), rnd.range(0.74, 0.9), low_y[k], h * rnd.range(0.025, 0.045), true, false);
    }
    // a few specks of paint near the end
    for (int k = 0; k < 10; k++) {
      const qreal t = rnd.range(0.82, 1.0);
      q.setPen(Qt::NoPen); q.setBrush(col);
      q.drawEllipse(QPointF(X(t), top(t) + h * rnd.range(0.0, 0.45)), h * 0.025, h * 0.02);
    }

    // the dry part: thin broken gaps along the stroke, few at first and more to the right, mostly in the top half
    q.setCompositionMode(QPainter::CompositionMode_DestinationOut);
    for (int k = 0; k < 170; k++) {
      const qreal t0 = 0.26 + 0.74 * std::sqrt(rnd.next());
      const qreal len = rnd.range(0.01, 0.10) * (0.6 + t0);
      const qreal band = t0 < 0.5 ? 0.48 : std::min(0.48 + 0.6 * (t0 - 0.5), 0.75);
      const qreal yf = rnd.range(0.05, band) * (t0 < 0.4 ? rnd.range(0.4, 1.0) : 1.0);
      const qreal gw = h * rnd.range(0.015, 0.05) * (0.6 + t0);
      // a gap of a few pieces, each a little up or down, thinner or wider
      qreal t = t0;
      qreal y = top(t0) + h * yf;
      const int pieces = 2 + int(rnd.next() * 4);
      for (int j = 0; j < pieces && t < 1.0; j++) {
        const qreal t1 = std::min(1.0, t + len / pieces * rnd.range(0.6, 1.4));
        const qreal y1 = y + h * rnd.range(-0.012, 0.012) - h * 0.16 * (t1 - t);
        q.setPen(QPen(QColor(0, 0, 0, 255), gw * rnd.range(0.6, 1.4), Qt::SolidLine, Qt::RoundCap));
        q.drawLine(QPointF(X(t), y), QPointF(X(t1), y1));
        t = t1 + len / pieces * rnd.range(0.0, 0.3);
        y = y1;
      }
    }
    for (int k = 0; k < 40; k++) {
      const qreal t0 = rnd.range(0.3, 0.95), t1 = std::min(1.0, t0 + rnd.range(0.02, 0.09));
      const qreal yf = rnd.range(0.02, 0.14);
      q.setPen(QPen(QColor(0, 0, 0, 255), h * rnd.range(0.015, 0.04), Qt::SolidLine, Qt::RoundCap));
      q.drawLine(QPointF(X(t0), top(t0) + h * yf), QPointF(X(t1), top(t1) + h * yf));
    }
    // a gap that splits the point from the lower streaks
    {
      QPainterPath s;
      for (int i = 0; i <= 40; i++) { const qreal t = 0.55 + 0.3 * i / 40; const qreal y = std::min(bottom(t), bottom(0.5)) - h * 0.06; i ? s.lineTo(X(t), y) : s.moveTo(X(t), y); }
      q.setPen(QPen(QColor(0, 0, 0, 255), h * 0.03, Qt::SolidLine, Qt::RoundCap));
      q.drawPath(s);
    }
  }
  QPainter p(&img);
  p.setRenderHint(QPainter::Antialiasing);
  // the neon glow: the paint itself, faint and spread around
  QImage tint = paint;
  {
    QPainter t(&tint);
    t.setCompositionMode(QPainter::CompositionMode_SourceIn);
    QColor g = col; g.setAlpha(255);
    t.fillRect(tint.rect(), g);
  }
  p.setOpacity(0.05);
  for (int r : {3, 6, 9})
    for (int a = 0; a < 12; a++) {
      const qreal ang = a * M_PI / 6.0;
      p.drawImage(QPointF(r * std::cos(ang), r * std::sin(ang) * 0.8), tint);
    }
  p.setOpacity(1.0);
  p.drawImage(0, 0, paint);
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
  // cyan steady) with a line under it; on the right the set speed in a white box, under it what sets the speed
  // (ACC / E2E / OFF in white text) and over it the speed applied now and why (the curve's: "커브 65")
  {
    const int area_top = top_y + 168;
    const float v_ego_disp = std::max(0.0f, (float)car_state.getVEgoCluster()) * ms_to_disp;
    const QString speed_str = QString::number((int)(v_ego_disp + 0.5f));
    const float a_ego = car_state.getAEgo();
    const QColor glow = a_ego > 0.25f ? QColor(60, 220, 120) : a_ego < -0.35f ? QColor(255, 70, 70) : NEON_CYAN;
    neonText(p, x0 + 6, area_top + 160, speed_str, speed_str.size() >= 3 ? 120 : 150, "SemiBold", glow);
    // on request a brush stroke from left to right, a little lower so it stands off the speed
    brushLine(p, x0, area_top + 200, 300, glow, 28);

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

    // the mode that is on (on request; it showed what set the speed at that moment, so mostly ACC in experimental
    // mode too): E2E with openpilot longitudinal (Autospeed is always on), else ACC; OFF when openpilot does not do the speed
    const bool long_active = sm["carControl"].getCarControl().getLongActive();
    const bool e2e = sm["selfdriveState"].getSelfdriveState().getExperimentalMode();
    const QString mode = !long_active ? QString("OFF") : e2e ? QString("E2E") : QString("ACC");
    // white text only, no coloured pill (on request)
    textAt(p, (int)capsule.center().x(), (int)capsule.bottom() + 43, mode, 26, "Bold", CT_WHITE, Qt::AlignHCenter);

    // the speed applied now and why, as the reference HUD: the lowest of the nav limiter's apply_kph / apply_source
    // (cameras, bumps, sections, route curve), the auto turn control's speed, the planner's vision curve speed (it is only set when it is
    // the lowest) and, on stock longitudinal, carState.exState.applyMaxSpeed. A small label over the number; the
    // curve family (vision "vturn", stock "curve") in its own slot left of it so the number does not hop between the
    // two places when the deciding source changes
    struct Slow { float kph; QString label; bool curve; };
    std::vector<Slow> slows;
    const NaviCtrl ctrl = readNaviCtrl();
    if (ctrl.fresh && ctrl.apply_kph > 0 && !ctrl.apply_source.isEmpty()) {
      slows.push_back({ctrl.apply_kph, ctrl.apply_source.left(8), false});
    }
    // the auto turn control's speed for the turn (ATC on, speed only or steering and speed), the reference's "atc"
    if (sm.alive("carrotMan")) {
      const auto cm = sm["carrotMan"].getCarrotMan();
      if (cm.getDesiredSpeed() > 0 && cm.getDesiredSpeed() < 250) slows.push_back({(float)cm.getDesiredSpeed(), "atc", false});
    }
    const float curve_kph = sm["longitudinalPlan"].getLongitudinalPlan().getCurveSpeedKph();
    if (curve_kph > 0.5f) slows.push_back({curve_kph, "vturn", true});
    const float apply_max = ex_state.getApplyMaxSpeed();
    if (apply_max > 0.5f) slows.push_back({apply_max, ex_state.getCurveLimited() ? "curve" : "apply",
                                           ex_state.getCurveLimited()});
    const Slow *slow = nullptr;
    for (const Slow &c : slows) {
      if (is_cruise_set && c.kph < cruise_max - 0.5f && (slow == nullptr || c.kph < slow->kph)) slow = &c;
    }
    if (slow != nullptr) {
      // the reference colours: the nav app's sources orange, the curve family a deeper orange
      const QColor color = slow->curve ? QColor(255, 165, 0) : QColor(244, 172, 54);
      const int cx = slow->curve ? (int)capsule.left() - 46 : (int)capsule.center().x();
      const QString value = QString::number((int)(slow->kph * kph_to_disp + 0.5f));
      textAt(p, cx, area_top + (slow->curve ? 14 : 20), slow->label, slow->curve ? 22 : 24, "Bold", color,
             Qt::AlignHCenter, true);
      textAt(p, cx, area_top + (slow->curve ? 46 : 58), value, slow->curve ? 36 : 46, "Bold", color,
             Qt::AlignHCenter, true);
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
}

// top line: CPU / GPU load, the battery's V / A and the S20's GPS accuracy on the left (on request), the steering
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
  if (!driving_model.isEmpty()) right_str = driving_model + "  " + right_str;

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

  // then the S20's own GPS as the phone ROM's HUD shows it (on request): the GPS icon, "GPS" and the accuracy, only
  // while it is 0.01..20 m (and the fix came in the last 3 s), else nothing
  const float acc = sm["gpsLocationExternal"].getGpsLocationExternal().getHorizontalAccuracy();
  const bool gps_fresh = sm.rcv_frame("gpsLocationExternal") > 0 &&
                         nanos_since_boot() - sm.rcv_time("gpsLocationExternal") < 3e9;
  if (gps_fresh && acc >= 0.01f && acc <= 20.f) {
    static const QPixmap gps_icon = infoIcon("gps");
    p.drawPixmap(tx, 19, gps_icon);
    tx += 34 + 8;
    p.setPen(QColor(0xff, 0xff, 0xff, 200));
    p.drawText(QRect(tx, 12, 300, 48), Qt::AlignLeft | Qt::AlignVCenter, "GPS " + QString::number(acc, 'f', 1) + "m");
  }

  drawBigModel(p, 46, 58);
  p.restore();
}

// the big model on the Jetson under the CPU load, as the phone ROM's HUD (on request; further right the traffic light
// would cover it): the time of one frame while it drives (the camera image's warp on the phone, the LAN and the Jetson;
// every 50 ms a new one is due), else what it is doing. Nothing when it is not used (BigModelState, selfdrive/modeld/big_model.py)
void GlbHudRenderer::drawBigModel(QPainter &p, int x, int y) {
  const SubMaster &sm = *(uiState()->sm);
  const bool driving = big_model_state == "driving";
  if (!driving) big_model_ms = 0.f;
  if (big_model_state.empty()) return;

  const QColor green(74, 222, 128), orange(244, 172, 54), red(255, 90, 90), grey(255, 255, 255, 200);
  QString value;
  QColor color = grey;
  if (driving) {
    value = "--";
    if (sm.alive("modelV2")) {
      const float ms = sm["modelV2"].getModelV2().getModelExecutionTime() * 1000.f;
      big_model_ms = big_model_ms > 0.f ? big_model_ms + (ms - big_model_ms) * 0.2f : ms;  // over ~1 s (5 a second)
      value = QString::number(qRound(big_model_ms)) + "ms";
      color = big_model_ms <= 40.f ? green : big_model_ms <= 50.f ? orange : red;
    }
  } else if (big_model_state == "switching") {
    value = QString::fromUtf8("전환 중");
    color = orange;
  } else if (big_model_state == "ready") {
    value = QString::fromUtf8("준비됨");
    color = green;
  } else if (big_model_state == "connecting") {
    value = QString::fromUtf8("연결 중");
  } else {  // off: stopped too often in this drive
    value = QString::fromUtf8("꺼짐");
    color = red;
  }

  static const QPixmap icon = infoIcon("chip");
  const QFontMetrics fm(p.font());
  const QString name = QString::fromUtf8("외부 모델 ");
  p.drawPixmap(x, y + 7, icon);
  x += 34 + 8;
  p.setPen(grey);
  p.drawText(QRect(x, y, 300, 48), Qt::AlignLeft | Qt::AlignVCenter, name);
  p.setPen(color);
  p.drawText(QRect(x + fm.horizontalAdvance(name), y, 300, 48), Qt::AlignLeft | Qt::AlignVCenter, value);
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
