#include "selfdrive/ui/qt/offroad/jetson_wiring.h"

#include <QDir>
#include <QPainter>
#include <QPainterPath>

#include "common/util.h"
#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/ui.h"

namespace {

const QColor YELLOW("#f4c21b"), GREEN("#4fbf6c"), RED("#ff7b7f"), BLUE("#6fb1ff"), WHITE("#eef1f4"), GREY("#9aa3ad"), FAINT("#5b646e"),
             BOX("#262b31");
const int W = 1700, H = 640;  // drawn at this size, made smaller when the panel is narrower

QString readFile(const QString &path) {
  QFile f(path);
  return f.open(QIODevice::ReadOnly) ? QString::fromUtf8(f.readAll()).trimmed() : QString();
}

// sys: another folder in place of /sys, for tests on a PC
WiringState readWiring(const QString &sys) {
  WiringState s;
  const QString usb = sys + "/bus/usb/devices/";
  s.usb_known = QDir(usb).exists();
  for (const QString &name : QDir(usb).entryList(QDir::Dirs | QDir::NoDotAndDotDot)) {
    if (name.startsWith("usb") || name.contains(":")) continue;  // the phone's own port, and the parts of a device
    const QString vendor = readFile(usb + name + "/idVendor").toLower();
    if (vendor == "3801" || vendor == "bbaa") s.panda = true;  // as panda/python USB_VIDS
    if (readFile(usb + name + "/bDeviceClass") == "09") s.hub = true;
  }
  const QString power = sys + "/class/power_supply/";
  for (const char *p : {"usb", "ac"}) s.charger |= readFile(power + p + "/online") == "1";

  const QStringList lans = QDir(sys + "/class/net").entryList({"eth*"}, QDir::Dirs | QDir::NoDotAndDotDot, QDir::Name);
  if (!lans.isEmpty()) {
    s.lan = true;
    const QString lan = sys + "/class/net/" + lans[0];
    const QString carrier = readFile(lan + "/carrier");
    s.cable = carrier.isEmpty() ? -1 : carrier.toInt();
    // device: the USB device's network part, the device itself one up
    s.lan_usb_speed = readFile(QFileInfo(lan + "/device").canonicalFilePath() + "/../speed").toInt();
  }
  return s;
}

void text(QPainter &p, const QRectF &r, int flags, const QString &t, int size, QFont::Weight weight, const QColor &color) {
  QFont font = InterFont(size, weight);
  while (size > 18 && QFontMetrics(font).horizontalAdvance(t) > r.width()) font.setPixelSize(--size);
  p.setFont(font);
  p.setPen(color);
  p.drawText(r, flags, t);
}

// a cable: solid in its colour when it is connected, else dotted and grey
void cable(QPainter &p, const QPointF &a, const QPointF &b, const QColor &color, bool on, bool sideways = false) {
  QPainterPath path(a);
  const QPointF d = b - a;
  if (sideways) path.cubicTo(a + QPointF(d.x() / 2, 0), b - QPointF(d.x() / 2, 0), b);
  else path.cubicTo(a + QPointF(0, d.y() / 2), b - QPointF(0, d.y() / 2), b);
  QPen pen(on ? color : FAINT, on ? 7 : 6, on ? Qt::SolidLine : Qt::CustomDashLine, Qt::RoundCap);
  if (!on) pen.setDashPattern({0.1, 3.0});
  p.setPen(pen);
  p.setBrush(Qt::NoBrush);
  p.drawPath(path);
}

}  // namespace

JetsonWiring::JetsonWiring(QWidget *parent) : QWidget(parent) {
  setFixedHeight(H);
  timer.setInterval(1000);
  QObject::connect(&timer, &QTimer::timeout, this, &JetsonWiring::refresh);
}

void JetsonWiring::showEvent(QShowEvent *event) {
  refresh();
  timer.start();
}

void JetsonWiring::hideEvent(QHideEvent *event) {
  timer.stop();
}

void JetsonWiring::refresh() {
  static const QString sys = QString::fromStdString(util::getenv("WIRING_SYS", "/sys"));
  WiringState s = readWiring(sys);
  if (uiState()->scene.started) s.big_model = params.get("BigModelState");  // selfdrive/modeld/big_model.py
  if (!(s == state)) {
    state = s;
    update();
  }
}

// the first thing to do, from the phone on
QString JetsonWiring::hint(QColor &color) const {
  color = YELLOW;
  if (!state.usb_known && !state.jetson()) return tr("The phone's USB list cannot be read, so the connections are not shown.");
  if (state.usb_known && !state.hub && !state.lan) return tr("Plug the USB hub into the phone.");
  if (state.usb_known && !state.charger) return tr("Plug the car charger into the hub's PD port.");
  if (state.usb_known && !state.panda) return tr("The panda is not seen. Check its cable and the car's power.");
  if (state.usb_known && !state.lan) return tr("The phone does not know this hub's LAN port. Another hub or LAN adapter is needed.");
  if (state.lan_usb_speed > 0 && state.lan_usb_speed < 5000) return tr("The LAN port runs on slow USB. Turn the hub's USB-C plug over.");
  if (state.jetson()) {
    color = GREEN;
    return state.big_model == "driving" ? tr("Driving now with the Jetson.") : tr("The Jetson is connected.");
  }
  if (state.cable == 0) return tr("Nothing at the other end of the LAN cable. Check the cable and the Jetson's power.");
  if (state.big_model == "off") return tr("The Jetson stopped several times. It is tried again from the next start.");
  if (state.big_model == "connecting") return tr("Connecting to the Jetson. It takes a while after it is switched on.");
  color = GREEN;
  return state.cable == 1 ? tr("All cables are in. The Jetson is connected when the car starts.")
                          : tr("The phone knows the LAN port. The Jetson is checked when the car starts.");
}

void JetsonWiring::paintEvent(QPaintEvent *event) {
  QPainter p(this);
  p.setRenderHint(QPainter::Antialiasing);
  const qreal k = std::min(width() / qreal(W), height() / qreal(H));
  p.translate((width() - W * k) / 2, 0);
  p.scale(k, k);

  const QRectF phone(50, 90, 300, 150), hub(620, 70, 1030, 130);
  const qreal pd_x = 960, usb_x = 1230, lan_x = 1510, port_y = 150, item_y = 385;
  const qreal charger_x = 462, panda_x = 855, jetson_x = 1312;
  const bool hub_on = state.hub || state.lan;

  cable(p, {phone.right(), phone.center().y()}, {hub.left(), hub.center().y()}, WHITE, hub_on, true);
  cable(p, {pd_x, port_y + 22}, {charger_x, item_y - 62}, YELLOW, state.charger);
  cable(p, {usb_x, port_y + 22}, {panda_x, item_y - 62}, BLUE, state.panda);
  cable(p, {lan_x, port_y + 26}, {jetson_x, item_y - 62}, GREEN, state.cable == 1 || state.jetson());

  // the phone
  p.setPen(QPen(WHITE, 10));
  p.setBrush(BOX);
  p.drawRoundedRect(phone, 28, 28);
  p.setPen(Qt::NoPen);
  p.setBrush(WHITE);
  p.drawEllipse(QPointF(phone.left() + 34, phone.center().y()), 8, 8);
  text(p, phone.adjusted(50, 0, -10, 0), Qt::AlignCenter, "GC pilot", 42, QFont::Bold, YELLOW);

  // the hub and its ports
  p.setPen(QPen(FAINT, 4));
  p.setBrush(BOX);
  p.drawRoundedRect(hub, 26, 26);
  text(p, QRectF(hub.left() + 36, hub.top(), 230, hub.height()), Qt::AlignLeft | Qt::AlignVCenter, tr("USB hub"), 46, QFont::Bold, WHITE);
  const struct { qreal x; const char *name; QColor color; } ports[] = {{pd_x, "PD", YELLOW}, {usb_x, "USB-A", BLUE}, {lan_x, "LAN", GREEN}};
  for (const auto &port : ports) {
    text(p, QRectF(port.x - 90, hub.top() + 10, 180, 40), Qt::AlignCenter, port.name, 34, QFont::DemiBold, GREY);
  }
  p.setPen(QPen(YELLOW, 5));
  p.setBrush(Qt::black);
  p.drawRoundedRect(QRectF(pd_x - 28, port_y - 13, 56, 26), 13, 13);
  p.drawLine(QPointF(pd_x - 13, port_y), QPointF(pd_x + 13, port_y));
  p.setPen(QPen(BLUE, 5));
  p.drawRoundedRect(QRectF(usb_x - 32, port_y - 16, 64, 32), 5, 5);
  p.fillRect(QRectF(usb_x - 22, port_y - 8, 44, 9), BLUE);
  p.setPen(QPen(GREEN, 5));
  p.drawRoundedRect(QRectF(lan_x - 28, port_y - 21, 56, 42), 4, 4);
  for (int i = -2; i <= 2; i++) p.drawLine(QPointF(lan_x + i * 9, port_y - 13), QPointF(lan_x + i * 9, port_y - 4));

  // the charger
  p.setPen(QPen(WHITE, 7));
  p.setBrush(BOX);
  p.drawRoundedRect(QRectF(charger_x - 36, item_y - 50, 72, 72), 14, 14);
  p.drawRoundedRect(QRectF(charger_x - 22, item_y + 22, 44, 30), 8, 8);
  p.setPen(Qt::NoPen);
  p.setBrush(YELLOW);
  p.drawPolygon(QPolygonF({{charger_x + 6, item_y - 42}, {charger_x - 17, item_y - 10}, {charger_x - 3, item_y - 10},
                           {charger_x - 6, item_y + 14}, {charger_x + 17, item_y - 20}, {charger_x + 3, item_y - 20}}));

  // the panda: a box with its plug
  p.setBrush(QColor("#d9482f"));
  p.drawRoundedRect(QRectF(panda_x - 50, item_y - 42, 100, 80), 12, 12);
  p.setBrush(QColor("#f0694c"));
  p.drawRoundedRect(QRectF(panda_x - 50, item_y - 42, 100, 24), 12, 12);
  p.setBrush(Qt::black);
  p.drawRoundedRect(QRectF(panda_x - 22, item_y - 4, 44, 24), 4, 4);
  p.setBrush(WHITE);
  p.drawRect(QRectF(panda_x - 13, item_y + 5, 26, 6));

  // the Jetson: a chip
  p.setPen(QPen(WHITE, 6, Qt::SolidLine, Qt::RoundCap));
  for (int i = -1; i <= 1; i++) {
    p.drawLine(QPointF(jetson_x + i * 22, item_y - 56), QPointF(jetson_x + i * 22, item_y + 56));
    p.drawLine(QPointF(jetson_x - 56, item_y + i * 22), QPointF(jetson_x + 56, item_y + i * 22));
  }
  p.setBrush(BOX);
  p.drawRoundedRect(QRectF(jetson_x - 40, item_y - 40, 80, 80), 12, 12);
  p.setPen(QPen(GREEN, 6));
  p.drawRoundedRect(QRectF(jetson_x - 17, item_y - 17, 34, 34), 6, 6);

  // each part's name, its cable and whether it is there
  auto label = [&](const QRectF &r, const QString &name, const QString &what, const QString &status, const QColor &color,
                   const QColor &what_color = GREY) {
    text(p, QRectF(r.left(), r.top(), r.width(), 52), Qt::AlignLeft | Qt::AlignVCenter, name, 44, QFont::Bold, WHITE);
    text(p, QRectF(r.left(), r.top() + 52, r.width(), 44), Qt::AlignLeft | Qt::AlignVCenter, what, 34, QFont::Normal, what_color);
    p.setPen(Qt::NoPen);
    p.setBrush(color);
    p.drawEllipse(QPointF(r.left() + 10, r.top() + 122), 10, 10);
    text(p, QRectF(r.left() + 30, r.top() + 98, r.width() - 30, 48), Qt::AlignLeft | Qt::AlignVCenter, status, 36, QFont::DemiBold, color);
  };
  auto seen = [&](bool on) { return on ? tr("Connected") : state.usb_known ? tr("Not connected") : tr("Not known"); };
  auto tint = [&](bool on) { return on ? GREEN : GREY; };
  label(QRectF(60, 262, 330, 150), tr("Phone"), tr("the hub's USB-C cable"), seen(hub_on), tint(hub_on));
  label(QRectF(charger_x + 60, 325, 275, 150), tr("Car charger"), tr("USB-C cable"), state.charger ? tr("Connected") : tr("Not connected"),
        tint(state.charger));
  label(QRectF(panda_x + 75, 325, 295, 150), tr("Panda"), tr("A-A cable without 5V"), seen(state.panda), tint(state.panda), RED);
  QString lan = tr("No LAN port seen");
  if (state.jetson()) lan = tr("Connected");
  else if (state.lan) lan = state.cable == 1 ? tr("LAN cable is in") : state.cable == 0 ? tr("No LAN cable") : tr("LAN port is ready");
  label(QRectF(jetson_x + 80, 325, 295, 150), "Jetson", tr("LAN cable"), lan, state.jetson() ? GREEN : state.lan ? YELLOW : GREY);

  QColor color;
  const QString todo = hint(color);
  p.setPen(Qt::NoPen);
  p.setBrush(BOX);
  p.drawRoundedRect(QRectF(40, 512, W - 80, 92), 22, 22);
  text(p, QRectF(78, 512, W - 156, 92), Qt::AlignLeft | Qt::AlignVCenter, todo, 42, QFont::DemiBold, color);
}
