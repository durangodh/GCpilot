#include "selfdrive/ui/qt/sidebar.h"

#include <QFile>
#include <QNetworkInterface>
#include <QMouseEvent>

#include "selfdrive/ui/qt/util.h"

// GC pilot: the phone's IPv4 address on the car's network: Wi-Fi first, then its own hotspot, then USB; never the
// mobile data one (nothing in the car can reach it)
static QString phoneAddress() {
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
  return best;
}

void Sidebar::drawMetric(QPainter &p, const QPair<QString, QString> &label, QColor c, int y) {
  const QRect rect = {36, y, 228, 128};

  // npilot: 카드 바탕, 왼쪽 상태 색 띠, 굵은 이름과 그 아래 회색 값(왼쪽 정렬)
  p.setPen(Qt::NoPen);
  p.setBrush(QColor(0x26, 0x2b, 0x31));
  p.drawRoundedRect(rect, 22, 22);
  p.setBrush(QBrush(c));
  p.drawRoundedRect(QRect(rect.x() + 12, rect.y() + 16, 7, rect.height() - 32), 4, 4);

  const QRect text = rect.adjusted(34, 14, -8, -14);
  p.setPen(QColor(0xee, 0xf1, 0xf4));
  p.setFont(InterFont(39, QFont::Bold));
  p.drawText(text, Qt::AlignLeft | Qt::AlignTop, label.first);
  p.setPen(QColor(0x9a, 0xa4, 0xb0));
  p.setFont(InterFont(34));
  p.drawText(text, Qt::AlignLeft | Qt::AlignBottom, label.second);
}

Sidebar::Sidebar(QWidget *parent) : QFrame(parent), onroad(false), flag_pressed(false), settings_pressed(false), mic_indicator_pressed(false) {
  home_img = loadPixmap("../assets/images/button_home.png", home_btn.size());
  settings_img = loadPixmap("../assets/icons/settings.png", QSize(64, 64));
  mic_img = loadPixmap("../assets/icons/microphone.png", QSize(30, 30));
  link_img = loadPixmap("../assets/icons/link.png", QSize(60, 60));

  connect(this, &Sidebar::valueChanged, [=] { update(); });

  setAttribute(Qt::WA_OpaquePaintEvent);
  setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Expanding);
  setFixedWidth(300);

  QObject::connect(uiState(), &UIState::uiUpdate, this, &Sidebar::updateState);

  pm = std::make_unique<PubMaster>(std::vector<const char*>{"bookmarkButton"});
}

void Sidebar::mousePressEvent(QMouseEvent *event) {
  if (onroad && home_btn.contains(event->pos())) {
    flag_pressed = true;
    update();
  } else if (settings_btn.contains(event->pos())) {
    settings_pressed = true;
    update();
  } else if (recording_audio && mic_indicator_btn.contains(event->pos())) {
    mic_indicator_pressed = true;
    update();
  }
}

void Sidebar::mouseReleaseEvent(QMouseEvent *event) {
  if (flag_pressed || settings_pressed || mic_indicator_pressed) {
    flag_pressed = settings_pressed = mic_indicator_pressed = false;
    update();
  }
  if (onroad && home_btn.contains(event->pos())) {
    MessageBuilder msg;
    msg.initEvent().initBookmarkButton();
    pm->send("bookmarkButton", msg);
  } else if (settings_btn.contains(event->pos())) {
    emit openSettings();
  } else if (recording_audio && mic_indicator_btn.contains(event->pos())) {
    emit openSettings();  // the RecordAudio toggle went with the Toggles panel
  }
}

void Sidebar::offroadTransition(bool offroad) {
  onroad = !offroad;
  update();
}

void Sidebar::updateState(const UIState &s) {
  if (!isVisible()) return;

  auto &sm = *(s.sm);

  networking = networking ? networking : window()->findChild<Networking *>("");
  bool tethering_on = networking && networking->wifi->tethering_on;
  auto deviceState = sm["deviceState"].getDeviceState();
  setProperty("netType", tethering_on ? "Hotspot": network_type[deviceState.getNetworkType()]);
  int strength = tethering_on ? 4 : (int)deviceState.getNetworkStrength();
  setProperty("netStrength", strength > 0 ? strength + 1 : 0);

  // nPilotOS has no athena connection to show; show the GNSS fix instead. npilot_gpsd
  // publishes only fixes (about 1 Hz), so no recent message means no fix yet.
  ItemStatus gpsStatus = {{tr("GPS"), tr("SEARCH")}, warning_color};
  if (sm.rcv_frame("gpsLocationExternal") > 0 && nanos_since_boot() - sm.rcv_time("gpsLocationExternal") < 3e9) {
    int sats = sm["gpsLocationExternal"].getGpsLocationExternal().getSatelliteCount();
    gpsStatus = {{tr("GPS"), sats > 0 ? tr("%1 SATS").arg(sats) : tr("FIX")}, good_color};
  }
  setProperty("gpsStatus", QVariant::fromValue(gpsStatus));

  ItemStatus tempStatus = {{tr("TEMP"), tr("HIGH")}, danger_color};
  auto ts = deviceState.getThermalStatus();
  if (ts == cereal::DeviceState::ThermalStatus::GREEN) {
    tempStatus = {{tr("TEMP"), tr("GOOD")}, good_color};
  } else if (ts == cereal::DeviceState::ThermalStatus::YELLOW) {
    tempStatus = {{tr("TEMP"), tr("OK")}, warning_color};
  }
  setProperty("tempStatus", QVariant::fromValue(tempStatus));

  ItemStatus pandaStatus = {{tr("VEHICLE"), tr("ONLINE")}, good_color};
  if (s.scene.pandaType == cereal::PandaState::PandaType::UNKNOWN) {
    pandaStatus = {{tr("NO"), tr("PANDA")}, danger_color};
  }
  setProperty("pandaStatus", QVariant::fromValue(pandaStatus));

  setProperty("recordingAudio", s.scene.recording_audio);

  // the battery files change slowly (current_avg is the fuel gauge's average), read once a second
  if (nanos_since_boot() - battery_read_ns >= 1e9) {
    battery_read_ns = nanos_since_boot();
    updateBattery();
    const QString ip = phoneAddress();
    if (ip != ip_text) {
      ip_text = ip;
      update();
    }
  }
}

static QString readPowerSupply(const QString &file) {
  QFile f("/sys/class/power_supply/" + file);
  return f.open(QIODevice::ReadOnly) ? QString::fromUtf8(f.readAll()).trimmed() : QString();
}

void Sidebar::updateBattery() {
  // present 0: no battery, the phone runs on the car's power only
  if (readPowerSupply("battery/present") == "0") {
    setProperty("batteryStatus", QVariant::fromValue(ItemStatus{{tr("POWER"), tr("No battery")}, good_color}));
    return;
  }
  // a panda's power shows as ac (charger type TIMEOUT); the charge limit leaves a plugged-in
  // phone "Not charging"
  QString status = readPowerSupply("battery/status");
  bool charging = status == "Charging" || status == "Full";
  bool plugged = charging || readPowerSupply("usb/online") == "1" || readPowerSupply("ac/online") == "1" ||
                 readPowerSupply("wireless/online") == "1";
  QString capacity = readPowerSupply("battery/capacity");
  // battery current in mA: positive charges, negative drains
  bool current_ok = false;
  int current = readPowerSupply("battery/current_avg").toInt(&current_ok);
  QString amps = current_ok ? QString("%1%2 mA").arg(current > 0 ? "+" : "").arg(current) : "--";

  ItemStatus batteryStatus = {{tr("BATT %1%").arg(capacity), amps}, danger_color};
  if (charging) {
    batteryStatus = {{tr("CHG %1%").arg(capacity), amps}, good_color};
  } else if (plugged) {
    batteryStatus = {{tr("PLUG %1%").arg(capacity), amps}, warning_color};
  }
  setProperty("batteryStatus", QVariant::fromValue(batteryStatus));
}

void Sidebar::paintEvent(QPaintEvent *event) {
  QPainter p(this);
  p.setPen(Qt::NoPen);
  p.setRenderHint(QPainter::Antialiasing);

  p.fillRect(rect(), QColor(0x1d, 0x21, 0x26));

  // buttons: 설정은 어두운 둥근 버튼에 톱니 아이콘
  p.setOpacity(settings_pressed ? 0.65 : 1.0);
  p.setBrush(QColor(0x2f, 0x35, 0x3c));
  p.drawRoundedRect(settings_btn, 28, 28);
  p.drawPixmap(settings_btn.x() + (settings_btn.width() - settings_img.width()) / 2,
               settings_btn.y() + (settings_btn.height() - settings_img.height()) / 2, settings_img);
  p.setOpacity(onroad && flag_pressed ? 0.65 : 1.0);
  // 노란 GCPILOT 글자(주행 중에는 북마크 버튼 자리)
  p.setPen(QColor(0xf4, 0xc2, 0x1b));
  p.setFont(InterFont(37, QFont::Bold));
  p.drawText(QRect(0, home_btn.y(), width(), home_btn.height()), Qt::AlignCenter, "GCPILOT");
  p.setPen(Qt::NoPen);
  if (recording_audio) {
    p.setBrush(danger_color);
    p.setOpacity(mic_indicator_pressed ? 0.65 : 1.0);
    p.drawRoundedRect(mic_indicator_btn, mic_indicator_btn.height() / 2, mic_indicator_btn.height() / 2);
    int icon_x = mic_indicator_btn.x() + (mic_indicator_btn.width() - mic_img.width()) / 2;
    int icon_y = mic_indicator_btn.y() + (mic_indicator_btn.height() - mic_img.height()) / 2;
    p.drawPixmap(icon_x, icon_y, mic_img);
  }
  p.setOpacity(1.0);

  // network
  int x = (width() - (5 * 22 + 4 * 10)) / 2;
  const QColor gray(0x4a, 0x52, 0x5c);
  for (int i = 0; i < 5; ++i) {
    p.setBrush(i < net_strength ? QColor(0xee, 0xf1, 0xf4) : gray);
    p.drawEllipse(x, 196, 22, 22);
    x += 32;
  }

  // GC pilot: the phone's address instead of the network type (shrunk to fit the sidebar)
  p.setPen(QColor(0x9a, 0xa4, 0xb0));
  const QRect r = QRect(0, 230, width(), 48);
  const QString addr = ip_text.isEmpty() ? tr("No address") : ip_text;
  int font_size = 37;
  p.setFont(InterFont(font_size));
  while (font_size > 22 && p.fontMetrics().horizontalAdvance(addr) > width() - 24) {
    p.setFont(InterFont(--font_size));
  }
  p.drawText(r, Qt::AlignCenter, addr);

  // metrics
  drawMetric(p, temp_status.first, temp_status.second, 338);
  drawMetric(p, panda_status.first, panda_status.second, 496);
  drawMetric(p, gps_status.first, gps_status.second, 654);
  drawMetric(p, battery_status.first, battery_status.second, 812);
}
