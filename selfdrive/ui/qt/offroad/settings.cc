#include <cassert>
#include <cmath>
#include <string>
#include <tuple>
#include <vector>
#include <thread>
#include <cstdlib>

#include <QDebug>

#include "common/watchdog.h"
#include "common/util.h"
#include "selfdrive/ui/qt/network/networking.h"
#include "selfdrive/ui/qt/offroad/settings.h"
#include "selfdrive/ui/qt/offroad/hud_panel.h"
#include "selfdrive/ui/qt/widgets/ssh_keys.h"
#include "selfdrive/ui/qt/qt_window.h"
#include "selfdrive/ui/qt/widgets/prime.h"
#include "selfdrive/ui/qt/widgets/scrollview.h"
#include "selfdrive/ui/qt/offroad/developer_panel.h"
#include "selfdrive/ui/qt/offroad/firehose.h"
#include "selfdrive/ui/qt/widgets/toggle.h"
#include "selfdrive/ui/ui.h"
#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/qt/qt_window.h"
#include "selfdrive/ui/qt/ntune/ntunepannel.h"

#include <QComboBox>
#include <QFileInfo>
#include <QProcess>
#include <QVBoxLayout>
#include <QTimer>
#include <QRegularExpression>
#include <QNetworkInterface>
#include <QAbstractItemView>
#include <QScroller>
#include <QListView>
#include <QListWidget>

// nPilotOS (Galaxy S20 rootfs): Android owns Wi-Fi, and there is no recording or developer setup
static bool isNpilot() {
  static const bool npilot = QFileInfo::exists("/etc/npilot-rootfs-version");
  return npilot;
}

// runs an Android command from the Ubuntu chroot the UI lives in
static QStringList androidCommand(const QStringList &args) {
  return QStringList{"-n", "chroot", "/proc/1/root"} + args;
}

NpilotNetworkPanel::NpilotNetworkPanel(QWidget *parent) : QWidget(parent) {
  QVBoxLayout *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(30);

  title = new QLabel(tr("Checking Wi-Fi..."));
  title->setStyleSheet("font-size: 70px; font-weight: 600;");
  layout->addWidget(title);

  detail = new QLabel();
  detail->setWordWrap(true);
  detail->setStyleSheet("font-size: 48px; color: #9aa4b0;");
  layout->addWidget(detail);

  layout->addSpacing(30);
  QPushButton *settings_btn = new QPushButton(tr("Wi-Fi Settings"));
  settings_btn->setStyleSheet(R"(
    QPushButton { height: 150px; border-radius: 26px; font-size: 52px; font-weight: 600; background-color: #2f353c; }
    QPushButton:pressed { background-color: #3a4149; }
  )");
  layout->addWidget(settings_btn);
  layout->addSpacing(40);
  // GC pilot: the phone's screen brightness (s20/brightnessd.py sets the backlight itself)
  layout->addWidget(new HudChoice("S20BrightnessAuto", tr("Screen brightness"),
                                  tr("Auto: while driving it follows the camera's exposure (as openpilot does), 50 % offroad. Manual: the level below."),
                                  {tr("Auto"), tr("Manual")}, {1, 0}));
  layout->addWidget(new HudStepper("S20Brightness", tr("Manual brightness"), tr("Used when the brightness is manual."), 10, " %", 10, 100));
  // GC pilot: SSH like an EON, port 8022 (s20/sshd.py)
  layout->addWidget(new ParamControl("SshEnabled", tr("Enable SSH"),
                                     tr("SSH into openpilot on port 8022 as root, keys only: comma's setup key (APM) and the GitHub keys below. The first time it installs the SSH server (needs the internet)."),
                                     "", this));
  layout->addWidget(new SshControl());
  // GC pilot: GC web on port 7000 (s20/web/gcweb.py), its address and password
  gcweb = new LabelControl(tr("GC web"), "", "");
  layout->addWidget(gcweb);
  layout->addStretch(1);
  QObject::connect(settings_btn, &QPushButton::clicked, [=]() {
    emit androidSettingsOpened();
    QProcess::startDetached("sudo", androidCommand({"/system/bin/am", "start", "-a", "android.settings.WIFI_SETTINGS"}));
  });

  status_proc = new QProcess(this);
  QObject::connect(status_proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), [=](int code, QProcess::ExitStatus st) {
    showStatus(QString::fromUtf8(status_proc->readAllStandardOutput()), st == QProcess::NormalExit && code == 0);
    if (refresh_pending) {
      refresh_pending = false;
      refresh();
    }
  });
  QObject::connect(status_proc, &QProcess::errorOccurred, [=](QProcess::ProcessError err) {
    if (err == QProcess::FailedToStart) showStatus("", false);
  });

  // a connect or disconnect changes addresses and routes; one refresh per burst
  coalesce = new QTimer(this);
  coalesce->setSingleShot(true);
  coalesce->setInterval(500);
  QObject::connect(coalesce, &QTimer::timeout, this, &NpilotNetworkPanel::refresh);
  monitor = new QProcess(this);
  QObject::connect(monitor, &QProcess::readyReadStandardOutput, [=]() {
    monitor->readAllStandardOutput();
    if (isVisible() && !coalesce->isActive()) coalesce->start();
  });
  monitor->start("ip", {"-o", "monitor", "address", "route", "link"});
}

void NpilotNetworkPanel::showEvent(QShowEvent *event) {
  QWidget::showEvent(event);
  refresh();
}

static QString localAddress() {
  QString found;
  for (const QNetworkInterface &iface : QNetworkInterface::allInterfaces()) {
    if (!(iface.flags() & QNetworkInterface::IsUp) || (iface.flags() & QNetworkInterface::IsLoopBack)) continue;
    for (const QNetworkAddressEntry &e : iface.addressEntries()) {
      if (e.ip().protocol() != QAbstractSocket::IPv4Protocol) continue;
      if (iface.name() == "wlan0") return e.ip().toString();  // Wi-Fi first, else the hotspot's
      if (found.isEmpty() && (iface.name().startsWith("wlan") || iface.name().startsWith("swlan") || iface.name().startsWith("ap"))) {
        found = e.ip().toString();
      }
    }
  }
  return found;
}

void NpilotNetworkPanel::refreshGcWeb() {
  const QString password = QString::fromStdString(Params().get("GcWebPassword")).trimmed();
  const QString ip = localAddress();
  gcweb->setText(password.isEmpty() ? tr("starting...") : tr("password %1").arg(password));
  gcweb->setDescription(tr("From another phone or PC on the same Wi-Fi or hotspot: the GC web app, or a browser at http://%1:7000, user gc. Settings, update, drive logs and the road camera.")
                            .arg(ip.isEmpty() ? tr("<phone address>") : ip));
  gcweb->showDescription();
}

void NpilotNetworkPanel::refresh() {
  refreshGcWeb();
  if (status_proc->state() != QProcess::NotRunning) {
    refresh_pending = true;
    return;
  }
  status_proc->start("sudo", androidCommand({"/system/bin/cmd", "wifi", "status"}));
}

void NpilotNetworkPanel::showStatus(const QString &out, bool ok) {
  if (!ok || out.isEmpty()) {
    title->setText(tr("Wi-Fi status unavailable"));
    detail->setText(tr("Open the Wi-Fi settings to check the connection."));
    return;
  }
  if (out.contains("Wifi is disabled")) {
    title->setText(tr("Wi-Fi is off"));
    detail->setText(tr("Turn on Wi-Fi and connect to a network in the Wi-Fi settings."));
    return;
  }
  QRegularExpressionMatch ssid = QRegularExpression("Wifi is connected to \"(.*)\"").match(out);
  if (!ssid.hasMatch()) {
    title->setText(tr("Not connected"));
    detail->setText(tr("Connect to a Wi-Fi network in the Wi-Fi settings."));
    return;
  }

  auto field = [&](const QString &re) { return QRegularExpression(re).match(out).captured(1); };
  QString ip = field("IP: /([0-9.]+)");
  QString rssi = field("RSSI: (-?\\d+)");
  QString speed = field("Link speed: (\\d+)Mbps");
  QString freq = field("Frequency: (\\d+)MHz");
  bool internet = out.contains("VALIDATED");

  title->setText(internet ? tr("Connected") : tr("Connected, no internet"));
  QStringList lines;
  lines << tr("Network: %1").arg(ssid.captured(1));
  lines << tr("IP address: %1").arg(ip.isEmpty() ? tr("none yet") : ip);
  if (!rssi.isEmpty()) {
    int dbm = rssi.toInt();
    QString quality = dbm >= -55 ? tr("Excellent") : dbm >= -67 ? tr("Good") : dbm >= -75 ? tr("Fair") : tr("Weak");
    lines << tr("Signal: %1 (%2 dBm)").arg(quality).arg(dbm);
  }
  if (!speed.isEmpty()) {
    QString band = freq.isEmpty() ? "" : QString(" · %1 GHz").arg(freq.toInt() >= 5000 ? (freq.toInt() >= 5925 ? "6" : "5") : "2.4");
    lines << tr("Link speed: %1 Mbps").arg(speed) + band;
  }
  detail->setText(lines.join("\n"));
}

// The driving view reads IsMetric only in its showEvent (at most every 5 s):
// apply the unit toggle now instead of on some later show.
static void applyMetricNow(ParamControl *toggle) {
  QObject::connect(toggle, &ToggleControl::toggleFlipped, [](bool) {
    uiState()->scene.is_metric = Params().getBool("IsMetric");  // 확인창에서 취소하면 값이 그대로
  });
}

DevicePanel::DevicePanel(SettingsWindow *parent) : ListWidget(parent) {
  // nPilotOS never registers with comma (no dongle ID); the serial is the phone's (system/hardware/s20 get_serial)
  // and sits next to the panel title
  if (!isNpilot()) {
    addItem(new LabelControl(tr("Dongle ID"), getDongleId().value_or(tr("N/A"))));
    addItem(new LabelControl(tr("Serial"), params.get("HardwareSerial").c_str()));
  }

  pair_device = new ButtonControl(tr("Pair Device"), tr("PAIR"),
                                  tr("Pair your device with comma connect (connect.comma.ai) and claim your comma prime offer."));
  connect(pair_device, &ButtonControl::clicked, [=]() {
    PairingPopup popup(this);
    popup.exec();
  });
  addItem(pair_device);

  // npilot: 위쪽 큰 캘리브레이션 버튼은 없앴다(아래 캘리브레이션 줄의 재설정과 같다)

  // offroad-only buttons

  auto dcamBtn = new ButtonControl(tr("Driver Camera"), tr("PREVIEW"),
                                   tr("Preview the driver facing camera to ensure that driver monitoring has good visibility. (vehicle must be off)"));
  connect(dcamBtn, &ButtonControl::clicked, [=]() { emit showDriverView(); });
  addItem(dcamBtn);
  dcamBtn->setVisible(false);  // nPilot: hidden (kept for the DriverView plumbing)

  if (isNpilot()) addHeader(tr("Calibration"));
  resetCalibBtn = new ButtonControl(isNpilot() ? tr("Camera calibration") : tr("Reset Calibration"), tr("RESET"), "");
  connect(resetCalibBtn, &ButtonControl::showDescriptionEvent, this, &DevicePanel::updateCalibDescription);
  connect(resetCalibBtn, &ButtonControl::clicked, [&]() {
    if (!uiState()->engaged()) {
      if (ConfirmationDialog::confirm(tr("Are you sure you want to reset calibration?"), tr("Reset"), this)) {
        // Check engaged again in case it changed while the dialog was open
        if (!uiState()->engaged()) {
          params.remove("CalibrationParams");
          params.remove("LiveTorqueParameters");
          params.remove("LiveParameters");
          params.remove("LiveParametersV2");
          params.remove("LiveDelay");
          params.putBool("OnroadCycleRequested", true);
          updateCalibDescription();
        }
      }
    } else {
      ConfirmationDialog::alert(tr("Disengage to Reset Calibration"), this);
    }
  });
  addItem(resetCalibBtn);

  // npilot: lagd의 조향 지연 학습(LiveDelay). 캘리브레이션 설명에만 있던 것을 한 줄로
  steerLag = new LabelControl(tr("Steering lag learning"), "");
  addItem(steerLag);

  if (isNpilot()) addHeader(tr("Hardware"));
  auto retrainingBtn = new ButtonControl(tr("Review Training Guide"), tr("REVIEW"),
                                         isNpilot() ? "" : tr("Review the rules, features, and limitations of openpilot"));
  connect(retrainingBtn, &ButtonControl::clicked, [=]() {
    if (ConfirmationDialog::confirm(tr("Are you sure you want to review the training guide?"), tr("Review"), this)) {
      emit reviewTrainingGuide();
    }
  });
  addItem(retrainingBtn);

  if (Hardware::TICI()) {
    auto regulatoryBtn = new ButtonControl(tr("Regulatory"), tr("VIEW"), "");
    connect(regulatoryBtn, &ButtonControl::clicked, [=]() {
      const std::string txt = util::read_file("../assets/offroad/fcc.html");
      ConfirmationDialog::rich(QString::fromStdString(txt), this);
    });
    addItem(regulatoryBtn);
  }

  // npilot: 버튼에 지금 언어 이름
  QString current_language = tr("CHANGE");
  if (isNpilot()) {
    const QMap<QString, QString> all = getSupportedLanguages();
    current_language = all.key(uiState()->language, tr("CHANGE"));
  }
  auto translateBtn = new ButtonControl(isNpilot() ? tr("Language") : tr("Change Language"), current_language, "");
  connect(translateBtn, &ButtonControl::clicked, [=]() {
    QMap<QString, QString> langs = getSupportedLanguages();
    QString selection = MultiOptionDialog::getSelection(tr("Select a language"), langs.keys(), langs.key(uiState()->language), this);
    if (!selection.isEmpty()) {
      // put language setting, exit Qt UI, and trigger fast restart
      params.put("LanguageSetting", langs[selection].toStdString());
      qApp->exit(18);
      watchdog_kick(0);
    }
  });
  addItem(translateBtn);

  if (isNpilot()) {
    auto androidBtn = new ButtonControl(tr("System settings"), tr("OPEN"));
    connect(androidBtn, &ButtonControl::clicked, [=]() {
      emit androidSettingsOpened();
      QProcess::startDetached("sudo", androidCommand({"/system/bin/am", "start", "-a", "android.settings.SETTINGS"}));
    });
    addItem(androidBtn);
  }

  QObject::connect(uiState()->prime_state, &PrimeState::changed, [this] (PrimeState::Type type) {
    pair_device->setVisible(type == PrimeState::PRIME_TYPE_UNPAIRED);
  });
  /*QObject::connect(uiState(), &UIState::offroadTransition, [=](bool offroad) {
    for (auto btn : findChildren<ButtonControl *>()) {
      if (btn != pair_device && btn != resetCalibBtn) {
        btn->setEnabled(offroad);
      }
    }
  });*/

  // power buttons
  QHBoxLayout *power_layout = new QHBoxLayout();
  power_layout->setSpacing(22);
  power_layout->setContentsMargins(0, 36, 0, 0);

  QPushButton *reboot_btn = new QPushButton(tr("Reboot"));
  reboot_btn->setObjectName("reboot_btn");
  power_layout->addWidget(reboot_btn);
  QObject::connect(reboot_btn, &QPushButton::clicked, this, &DevicePanel::reboot);

  QPushButton *rebuild_btn = new QPushButton(tr("Rebuild"));
  rebuild_btn->setObjectName("rebuild_btn");
  power_layout->addWidget(rebuild_btn);
  QObject::connect(rebuild_btn, &QPushButton::clicked, this, &DevicePanel::rebuild);

  QPushButton *poweroff_btn = new QPushButton(tr("Power Off"));
  poweroff_btn->setObjectName("poweroff_btn");
  power_layout->addWidget(poweroff_btn);
  QObject::connect(poweroff_btn, &QPushButton::clicked, this, &DevicePanel::poweroff);

  if (!Hardware::PC()) {
    connect(uiState(), &UIState::offroadTransition, poweroff_btn, &QPushButton::setVisible);
  }

  // 큰 버튼은 채우지 않고, 전원 끄기만 빨간 글자·테두리로 구분
  setStyleSheet(R"(
    #reboot_btn, #rebuild_btn, #poweroff_btn { height: 130px; border-radius: 26px; background-color: #2f353c; font-size: 48px; font-weight: 600; }
    #reboot_btn:pressed, #rebuild_btn:pressed, #poweroff_btn:pressed { background-color: #3a4149; }
    #poweroff_btn { color: #ff7b7f; border: 2px solid rgba(229, 72, 77, 0.45); }
  )");
  addItem(power_layout);
}

void DevicePanel::showEvent(QShowEvent *event) {
  ListWidget::showEvent(event);
  // npilot: 값은 지연 시간, 설명은 학습 진행
  std::string bytes = params.get("LiveDelay");
  QString value = "--", desc;
  if (!bytes.empty()) {
    try {
      AlignedBuffer aligned_buf;
      capnp::FlatArrayMessageReader cmsg(aligned_buf.align(bytes.data(), bytes.size()));
      auto ld = cmsg.getRoot<cereal::Event>().getLiveDelay();
      value = QString("%1 s").arg(ld.getLateralDelay(), 0, 'f', 2);
      desc = ld.getCalPerc() < 100 ? tr("%1% · builds up above 54 km/h").arg(ld.getCalPerc()) : tr("Learned");
    } catch (kj::Exception) {}
  }
  steerLag->setText(value);
  steerLag->setDescription(desc);
}

void DevicePanel::updateCalibDescription() {
  // npilot: 설명은 짧게. 상태와 장치 방향만(조향 지연은 아래 줄, 토크 학습은 nTune에 있다)
  QString desc = tr("Not yet · it calibrates by itself while driving");
  std::string calib_bytes = params.get("CalibrationParams");
  if (!calib_bytes.empty()) {
    try {
      AlignedBuffer aligned_buf;
      capnp::FlatArrayMessageReader cmsg(aligned_buf.align(calib_bytes.data(), calib_bytes.size()));
      auto calib = cmsg.getRoot<cereal::Event>().getLiveCalibration();
      if (calib.getCalStatus() != cereal::LiveCalibrationData::Status::UNCALIBRATED) {
        double pitch = calib.getRpyCalib()[1] * (180 / M_PI);
        double yaw = calib.getRpyCalib()[2] * (180 / M_PI);
        desc = tr("Done · %1° %2, %3° %4")
                   .arg(QString::number(std::abs(pitch), 'g', 1), pitch > 0 ? tr("down") : tr("up"),
                        QString::number(std::abs(yaw), 'g', 1), yaw > 0 ? tr("left") : tr("right"));
      }
    } catch (kj::Exception) {
      qInfo() << "invalid CalibrationParams";
    }
  }
  resetCalibBtn->setDescription(desc);
}

void DevicePanel::reboot() {
  if (!uiState()->engaged()) {
    if (ConfirmationDialog::confirm(tr("Are you sure you want to reboot?"), tr("Reboot"), this)) {
      // Check engaged again in case it changed while the dialog was open
      if (!uiState()->engaged()) {
        params.putBool("DoReboot", true);
      }
    }
  } else {
    ConfirmationDialog::alert(tr("Disengage to Reboot"), this);
  }
}

void execAndReboot(const std::string& cmd) {
    system(cmd.c_str());
    Params().putBool("DoReboot", true);
}

void DevicePanel::rebuild() {
  if (!uiState()->engaged()) {
    if (ConfirmationDialog::confirm(tr("Are you sure you want to rebuild?"), tr("Rebuild"), this)) {
      if (!uiState()->engaged()) {
        std::thread worker(execAndReboot, "cd /data/openpilot; scons -c; rm .sconsign.dblite; rm -rf /tmp/scons_cache; rm prebuilt");
        worker.detach();
      }
    }
  } else {
    ConfirmationDialog::alert(tr("Disengage to Rebuild"), this);
  }
}

void DevicePanel::poweroff() {
  if (!uiState()->engaged()) {
    if (ConfirmationDialog::confirm(tr("Are you sure you want to power off?"), tr("Power Off"), this)) {
      // Check engaged again in case it changed while the dialog was open
      if (!uiState()->engaged()) {
        params.putBool("DoShutdown", true);
      }
    }
  } else {
    ConfirmationDialog::alert(tr("Disengage to Power Off"), this);
  }
}

void SettingsWindow::showEvent(QShowEvent *event) {
  android_settings_open = false;
  setCurrentPanel(0);
}

bool SettingsWindow::keepForAndroidSettings() {
  if (!android_settings_open) return false;
  if (focus_proc->state() != QProcess::NotRunning) {
    android_settings_open = false;
    return false;
  }
  device()->resetInteractiveTimeout();
  focus_proc->start("sudo", androidCommand({"/system/bin/dumpsys", "window", "displays"}));
  return true;
}

bool SettingsWindow::keepForUpdate() {
  if (!uiState()->scene.started || uiState()->engaged() || !software_panel->isVisible()) return false;
  // also between the updater's steps, while it is idle: a new version found ("New", the UPDATE button's "starting..."
  // until the updater takes it) and downloaded ("Ready", the INSTALL button). Else the 10 s timeout with the car on
  // went back to the driving screen in the middle of an update.
  Params params;
  const std::string state = params.get("UpdaterState");
  const bool busy = !state.empty() && state != "idle";
  if (!busy && !params.getBool("UpdaterFetchAvailable") && !params.getBool("UpdateAvailable")) return false;
  device()->resetInteractiveTimeout();
  return true;
}

void SettingsWindow::setCurrentPanel(int index, const QString &param) {
  if (!param.isEmpty()) {
    // Check if param ends with "Panel" to determine if it's a panel name
    if (param.endsWith("Panel")) {
      QString panelName = param;
      panelName.chop(5); // Remove "Panel" suffix

      // Find the panel by name
      for (int i = 0; i < nav_btns->buttons().size(); i++) {
        if (nav_btns->buttons()[i]->text() == tr(panelName.toStdString().c_str())) {
          index = i;
          break;
        }
      }
    } else {
      emit expandToggleDescription(param);
      emit scrollToToggle(param);
    }
  }

  panel_widget->setCurrentIndex(index);
  nav_btns->buttons()[index]->setChecked(true);
}

SettingsWindow::SettingsWindow(QWidget *parent) : QFrame(parent) {

  // setup two main layouts
  sidebar_widget = new QWidget;
  QVBoxLayout *sidebar_layout = new QVBoxLayout(sidebar_widget);
  panel_widget = new QStackedWidget();

  // close button
  QPushButton *close_btn = new QPushButton(tr("← Back"));
  close_btn->setStyleSheet(R"(
    QPushButton {
      font-size: 48px;
      font-weight: 600;
      margin: 0px;
      padding: 15px;
      border-width: 0;
      border-radius: 50px;
      color: #eef1f4;
      background-color: #2f353c;
    }
    QPushButton:pressed {
      background-color: #3a4149;
    }
  )");
  close_btn->setFixedSize(280, 108);
  sidebar_layout->addSpacing(10);
  sidebar_layout->addWidget(close_btn, 0, Qt::AlignLeft);
  sidebar_layout->addSpacing(10);
  QObject::connect(close_btn, &QPushButton::clicked, this, &SettingsWindow::closeSettings);

  // setup panels
  DevicePanel *device = new DevicePanel(this);
  QObject::connect(device, &DevicePanel::reviewTrainingGuide, this, &SettingsWindow::reviewTrainingGuide);
  QObject::connect(device, &DevicePanel::showDriverView, this, &SettingsWindow::showDriverView);
  QObject::connect(device, &DevicePanel::closeSettings, this, &SettingsWindow::closeSettings);
  QObject::connect(device, &DevicePanel::androidSettingsOpened, [=]() { android_settings_open = true; });

  QWidget *networking;
  if (isNpilot()) {
    auto np = new NpilotNetworkPanel(this);
    QObject::connect(np, &NpilotNetworkPanel::androidSettingsOpened, [=]() { android_settings_open = true; });
    networking = np;
  } else {
    auto nm = new Networking(this);
    QObject::connect(uiState()->prime_state, &PrimeState::changed, nm, &Networking::setPrimeType);
    networking = nm;
  }

  software_panel = new SoftwarePanel(this);
  QList<QPair<QString, QWidget *>> panels = {
    {tr("Device"), device},
    {tr("Network"), networking},
    {tr("Software"), software_panel},
    //{tr("Firehose"), new FirehosePanel(this)},
  };
  if (!isNpilot()) {
    panels.append({tr("Developer"), new DeveloperPanel(this)});
  }
  panels.append({tr("Options"), new CommunityPanel(this)});
  panels.append({tr("UI"), new UiPanel(this)});  // GC pilot: g_blinker's UI settings (driving screen)
  panels.append({tr("Cruise"), new CruisePanel(this)});  // GC pilot: auto-resume and the camera / bump slowdown
  panels.append({tr("NOO"), new NooPanel(this)});  // GC pilot: navigation lane change / turns, ESP32 blinker
  panels.append({tr("HUD"), new HudPanel(this)});  // GC pilot: HUD phone link and nav apps

  // 설정 파일이 아직 없어도(설치 직후) 보인다. 없으면 기본값을 보여 주고, 값을 바꾸면 만든다
  panels.append({"nTune", new nTuneMainWidget(this)});

  nav_btns = new QButtonGroup(this);
  for (auto &[name, panel] : panels) {
    QPushButton *btn = new QPushButton(name);
    btn->setCheckable(true);
    btn->setChecked(nav_btns->buttons().size() == 0);
    btn->setStyleSheet(R"(
      QPushButton {
        color: #6f7883;
        border: none;
        background: none;
        font-size: 58px;
        font-weight: 600;
        padding: 12px 28px;
        border-radius: 20px;
      }
      QPushButton:checked {
        color: #eef1f4;
        background-color: #1d2126;
        border-right: 8px solid #f4c21b;
      }
      QPushButton:pressed {
        color: #cdd3da;
      }
    )");
    btn->setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Expanding);
    nav_btns->addButton(btn);
    sidebar_layout->addWidget(btn, 0, Qt::AlignRight);

    const int lr_margin = (name != tr("Network") || isNpilot()) ? 50 : 0;  // Network panel handles its own margins
    panel->setContentsMargins(lr_margin, 25, lr_margin, 25);

    // npilot: 패널 위 큰 제목(nTune은 자체 머리말이 있어 생략)
    QWidget *page = panel;
    if (name != "nTune") {
      page = new QWidget(this);
      QVBoxLayout *page_layout = new QVBoxLayout(page);
      page_layout->setContentsMargins(0, 0, 0, 0);
      page_layout->setSpacing(0);
      QHBoxLayout *title_row = new QHBoxLayout();
      title_row->setContentsMargins(std::max(lr_margin, 50), 40, std::max(lr_margin, 50), 0);
      QLabel *panel_title = new QLabel(name);
      panel_title->setStyleSheet("font-size: 64px; font-weight: 700; background-color: transparent;");
      title_row->addWidget(panel_title);
      title_row->addStretch(1);
      if (panel == device && isNpilot()) {
        // 장치 제목 옆 일련번호
        QLabel *serial = new QLabel(QString::fromStdString(Params().get("HardwareSerial")));
        serial->setStyleSheet(controlValueStyle() + " color: #9aa4b0; background-color: transparent;");
        title_row->addWidget(serial, 0, Qt::AlignBottom);
      }
      page_layout->addLayout(title_row);
      page_layout->addWidget(panel, 1);
    }
    ScrollView *panel_frame = new ScrollView(page, this);
    panel_widget->addWidget(panel_frame);

    QObject::connect(btn, &QPushButton::clicked, [=, w = panel_frame]() {
      btn->setChecked(true);
      panel_widget->setCurrentWidget(w);
    });
  }
  if (isNpilot()) {
    focus_proc = new QProcess(this);
    QObject::connect(focus_proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), [=](int code, QProcess::ExitStatus st) {
      QString out = QString::fromUtf8(focus_proc->readAllStandardOutput());
      QString app = QRegularExpression("mFocusedApp=ActivityRecord\\{\\S+ \\S+ (\\S+)").match(out).captured(1);
      if (st != QProcess::NormalExit || code != 0 || app.isEmpty() || app == "com.npilot.home/.HomeActivity") {
        android_settings_open = false;
      }
    });
    QObject::connect(focus_proc, &QProcess::errorOccurred, [=](QProcess::ProcessError err) {
      if (err == QProcess::FailedToStart) android_settings_open = false;
    });
  }
  sidebar_layout->setContentsMargins(50, 50, 100, 50);

  // main settings layout, sidebar + main panel
  QHBoxLayout *main_layout = new QHBoxLayout(this);

  sidebar_widget->setFixedWidth(500);
  main_layout->addWidget(sidebar_widget);
  main_layout->addWidget(panel_widget);

  setStyleSheet(R"(
    * {
      color: white;
      font-size: 50px;
    }
    SettingsWindow {
      background-color: black;
    }
    QStackedWidget, ScrollView {
      background-color: #1d2126;
      border-radius: 30px;
    }
  )");
}


static QStringList get_list(const char* path)
{
  QStringList stringList;
  QFile textFile(path);
  if(textFile.open(QIODevice::ReadOnly))
  {
      QTextStream textStream(&textFile);
      while (true)
      {
        QString line = textStream.readLine();
        if (line.isNull())
            break;
        else
            stringList.append(line);
      }
  }

  return stringList;
}

CommunityPanel::CommunityPanel(SettingsWindow *parent) : ListWidget(parent) {

  QString selected_car = QString::fromStdString(Params().get("SelectedCar_v2"));

  // npilot: 제목은 고정, 설명에 지금 차종(고른 차종, 없으면 자동 인식된 차종)
  QString car_desc = selected_car;
  if (car_desc.isEmpty()) {
    std::string cp_bytes = params.get("CarParamsPersistent");
    if (!cp_bytes.empty()) {
      try {
        AlignedBuffer aligned_buf;
        capnp::FlatArrayMessageReader cmsg(aligned_buf.align(cp_bytes.data(), cp_bytes.size()));
        car_desc = tr("%1 · auto-detected").arg(QString::fromStdString(cmsg.getRoot<cereal::CarParams>().getCarFingerprint()));
      } catch (kj::Exception) {}
    }
  }
  auto changeCar = new ButtonControl(tr("Select your car"), tr("CHANGE"), car_desc);

  connect(changeCar, &ButtonControl::clicked, [=]() {
    QStringList items = get_list(Params().getParamPath("SupportedCars").c_str());
    items.insert(0, "[Not Selected]");
    QString selection = MultiOptionDialog::getSelection(tr("Select your car"), items, selected_car, this);
    if (!selection.isEmpty()) {
      if(selection == "[Not Selected]")
        Params().put("SelectedCar_v2", "");
      else
        Params().put("SelectedCar_v2", selection.toStdString());

      qApp->exit(18);
      watchdog_kick(0);
    }
  });
  // param, title, desc, icon, restart needed
  using ToggleDef = std::tuple<QString, QString, QString, QString, bool>;
  auto add_toggles = [&](const std::vector<ToggleDef> &defs) {
    for (auto &[param, title, desc, icon, needs_restart] : defs) {
      // nPilotOS has no driver camera stream (the UI would wait on it in reverse)
      if (isNpilot() && param == "DriverCameraOnReverse") continue;
      // loggerd always runs on comma devices; the toggle only gates it on nPilotOS
      if (!isNpilot() && (param == "NpilotLogging" || param == "NpilotRecordVideo")) continue;
      auto toggle = new ParamControl(param, title, desc, icon, this);

      bool locked = params.getBool((param + "Lock").toStdString());
      toggle->setEnabled(!locked);

      if (needs_restart && !locked) {
        restartOnChange(toggle, param);
      }

      addItem(toggle);
      toggles[param.toStdString()] = toggle;
    }
  };

  // ---- Vehicle
  addHeader(tr("Vehicle"));
  addItem(changeCar);
  add_toggles({
    {
      "SccOnBus2",
      tr("SCC on BUS 2 (Legacy CAN only)"),
      tr("If SCC is on bus 2, turn it on. Legacy CAN cars only, it does nothing on CAN FD cars."),
      "../assets/offroad/icon_road.png",
      true,
    },
    {
      "CanFdHda2",
      tr("CAN-FD HDA2"),
      "",
      "../assets/offroad/icon_road.png",
      true,
    },
    {
      "IsLdwsCar",
      tr("LDWS only"),
      tr("If your car only supports LDWS, turn it on."),
      "../assets/offroad/icon_warning.png",
      true,
    },
  });

  // ---- Cruise
  addHeader(tr("Cruise"));
  add_toggles({
    {
      "CruiseStateControl",
      tr("Openpilot controls Cruise State (Experimental)"),
      tr("Openpilot controls cruise on/off, gap and set speed."),
      "../assets/offroad/icon_road.png",
      true,
    },
    {
      "SyncSetSpeedWhileGas",
      tr("Sync set speed while gas pressed"),
      tr("The set speed is synchronized with the current speed while pressing the gas pedal."),
      "../assets/offroad/icon_road.png",
      true,
    },
  });
  // GC pilot: Autospeed 0 off / 1 always / 2 conditional (s20/controls/conditional_autospeed.py)
  addItem(new HudChoice("Autospeed", tr("Autospeed"), tr("openpilot longitudinal control only. Off: only the car ahead and the set speed. Always: the driving model's speed is always used too (slows for the road, curves and red lights ahead, and speeds up gently). Conditional: like Off, and the driving model's speed is used only while one of the conditions below is on, and with Traffic lights Off also when it plans to stop or slow down a lot (a red light)."), {tr("Off"), tr("Always"), tr("Conditional")}, {0, 1, 2}));
  // GC pilot: traffic light stop / go (s20/controls/signal_stop.py)
  addItem(new HudChoice("TrafficLightDetectMode", tr("Traffic lights"), tr("openpilot longitudinal control only. Stop: with no car ahead, below 82 km/h, the car stops where the driving model plans a stop for a red light. Gas cancels it, then no traffic light stop for 10 s. Stop and go: stopped at a light, it also starts by itself at the green (the model's plan, or the nav app's signal turning green). Not with the left blinker on, or turning left while the nav app's left arrow is off."), {tr("Off"), tr("Stop"), tr("Stop and go")}, {0, 1, 2}));
  addItem(new ParamControl("AutospeedCurve", tr("Conditional: curve"), tr("Autospeed Conditional: a curve ahead or driving in a curve, above 18 km/h, no blinker, not while following a car."), "", this));
  addItem(new ParamControl("AutospeedLead", tr("Conditional: slow or stopped car ahead"), tr("Autospeed Conditional: the car ahead is slower (keeping the gap needs braking) or stopped."), "", this));
  addItem(new HudStepper("AutospeedSignalSpeed", tr("Conditional: blinker below"), tr("Autospeed Conditional: a blinker below this speed, for a turn (not with a lane on that side above the lane change speed). 0 is off. Default 0"), 5, " km/h", 0, 100));
  addItem(new HudStepper("AutospeedBelowSpeed", tr("Conditional: below"), tr("Autospeed Conditional: below this speed with no car close ahead. 0 is off. Default 0"), 5, " km/h", 0, 100));
  // GC pilot: curve slowdown from the driving model or the nav route (s20/glb/noo_speed.py)
  addItem(new HudChoice("CurveSpeedSource", tr("Curve slowdown"), tr("openpilot longitudinal control only. Model: only from the curves the driving model sees ahead, no route curve slowdown. Map: from the curves of the nav app's route, only while it guides you to a destination; with no route the model does it. Both: the lower of the two. The map uses the Route curve speed and Lowest curve speed settings of the NOO panel. With Autospeed Always the driving model still slows for curves itself."), {tr("Model"), tr("Map"), tr("Both")}, {0, 1, 2}));
  // GC pilot: low-speed stop & go behind a lead (s20/controls/stop_go_assist.py)
  addItem(new HudChoice("StopGoLongAssist", tr("Stop and go assist"), tr("openpilot longitudinal control only, below 11 km/h behind a car. Stop: brakes harder when the planned braking is too weak to stop behind a stopped car. Start: within 3 s of a stop, starts with the car ahead as soon as the radar sees it pulling away (not at a red light). Soft stop: eases the last braking before the stop. Each choice keeps the ones before it on. Gas, brake or a lane change turn it off. Default Off"), {tr("Off"), tr("Stop"), tr("Stop + start"), tr("All")}, {0, 1, 2, 3}));
  addItem(new HudStepper("StopGoStopStrength", tr("Stop assist strength"), tr("The strongest braking of the stop assist: 1 is 0.7, 5 is 1.5, 10 is 2.5 m/s². 0 turns the stop assist off. Default 5"), 1, "", 0, 10));
  addItem(new HudStepper("StopGoStartStrength", tr("Start assist strength"), tr("The least accel of the start assist: 1 is 0.4, 5 is 1.2, 10 is 2.2 m/s². 0 turns the start assist off. Default 5"), 1, "", 0, 10));
  // GC pilot: the driving personality follows the distance button's gap (s20/controls/cruise_gap.py), no setting

  // ---- Steering and driving model
  addHeader(tr("Steering and driving model"));
  // GC pilot: e2e / lane lines (selfdrive/controls/neokii/lateral_lane_planner.py) / auto: e2e with sunnypilot's Blendful
  addItem(new HudChoice("UseLanelines", tr("Steering by"), tr("e2e: the driving model's steering. Lane lines: steers along the lane centre from the lane lines (a change applies from the next drive). Auto: the driving model's steering with a gentle pull toward the lane centre, stronger when the lane lines are clear, let go when they fade, in turns, lane changes, while the model goes around something and below 18 km/h (sunnypilot's Blendful, alpha). The dot in the left panel of the driving screen, between the temperatures and the set speed, shows what steers now: lane lines blue, e2e yellow (auto: blue while it pulls toward the lane centre)."), {tr("e2e"), tr("Lane lines"), tr("Auto")}, {0, 1, 2}));

  // ---- Lane change (GC pilot: g_blinker's blinker lane change, selfdrive/controls/lib/desire_helper.py)
  addHeader(tr("Lane change"));
  addItem(new ParamControl("LaneChangeEnabled", tr("Lane change assist"), tr("With the blinker on, the lane change starts the way chosen below. No lane change where the camera sees no lane or a road edge within 2.5 m on that side. Check the lane yourself."), "", this));
  addItem(new HudChoice("AutoLaneChangeEnabled", tr("Lane change mode"), tr("Nudge: a light push of the wheel toward the blinker starts it, also with a car in the blind spot. Auto: starts by itself the wait below after the blinker, once per blinker, only with room on that side and no car in the blind spot (and for 2 s after it), else as soon as that clears. A nudge still starts it at once."), {tr("Nudge"), tr("Auto")}, {0, 1}));
  addItem(new HudChoice("AutoLaneChangeTimer", tr("Auto lane change wait"), tr("Auto mode: time from the blinker to the start. Default 1.0s"), {"0.1s", "0.5s", "1.0s", "1.5s", "2.0s"}, {1, 2, 3, 4, 5}));
  addItem(new HudStepper("AutoLaneChangeSpeed", tr("Lane change from"), tr("Below this speed the blinker does not start a lane change. Default 50"), 10, " km/h", 0, 100));

  // ---- Display and alerts
  addHeader(tr("Display and alerts"));
  auto metric = new ParamControl("IsMetric", tr("Use Metric System"), tr("Display speed in km/h instead of mph."),
                                 "../assets/icons/metric.png", this);
  applyMetricNow(metric);
  restartOnChange(metric, "IsMetric");
  addItem(metric);
  toggles["IsMetric"] = metric;
  add_toggles({
    {
      "HapticFeedbackWhenSpeedCamera",
      tr("Haptic feedback (speed-cam alert)"),
      tr("Haptic feedback when a speed camera is detected"),
      "../assets/offroad/icon_openpilot.png",
      true,
    },
    /*{
      "UseExternalNaviRoutes",
      tr("Use external navi routes"),
      "",
      "../assets/offroad/icon_openpilot.png",
    },*/
    {
      "DriverCameraOnReverse",
      tr("Driver Camera On Reverse"),
      tr("Displays the driver camera when in reverse."),
      "../assets/icons/eye_open.png",
      false,
    },
  });

  // ---- Recording (nPilotOS: loggerd and video recording are off unless turned on here)
  if (isNpilot()) {
    addHeader(tr("Recording"));
    add_toggles({
      {
        "NpilotLogging",
        tr("Record drive logs"),
        tr("Records rlog/qlog while driving (no video)."),
        "../assets/offroad/icon_openpilot.png",
        false,
      },
      {
        "NpilotRecordVideo",
        tr("Record drive video"),
        tr("Records road and wide road video (HEVC, 20 Mbps each) with the logs, for analysis. Uses about 300 MB of storage a minute."),
        "../assets/offroad/icon_openpilot.png",
        false,
      },
      /*{
        "SendCarParamLogs",
        tr("Send car param logs (for debugging)"),
        tr(""),
        "../assets/icon_openpilot.png",
      },*/
    });
  }

  /*connect(toggles["SccOnBus2"], &ToggleControl::toggleFlipped, [=]() {
    updateToggles();
  });*/
}

// 인게이지 중 재시작 확인: 위에 주황 경고 표시, 글자는 일반 확인창보다 작게
class RestartWarningDialog : public DialogBase {
public:
  RestartWarningDialog(const QString &title, const QString &body, const QString &cancel, const QString &confirm, QWidget *parent)
      : DialogBase(parent) {
    QFrame *box = new QFrame(this);
    box->setObjectName("box");
    box->setStyleSheet(R"(
      #box { background-color: #1d2126; border: 2px solid rgba(255, 159, 67, 0.45); border-radius: 30px; }
      QLabel { background-color: transparent; border: none; }
      #title { font-size: 54px; font-weight: 700; color: #ff9f43; }
      #body { font-size: 46px; color: #cdd3da; }
      QPushButton { height: 130px; font-size: 46px; }
      #confirm_btn { color: #ff9f43; border: 2px solid rgba(255, 159, 67, 0.45); }
    )");
    QVBoxLayout *v = new QVBoxLayout(box);
    v->setContentsMargins(60, 56, 60, 48);
    v->setSpacing(0);

    QPixmap icon = QPixmap("../assets/offroad/icon_warning.png").scaledToWidth(120, Qt::SmoothTransformation);
    QPainter p(&icon);
    p.setCompositionMode(QPainter::CompositionMode_SourceIn);
    p.fillRect(icon.rect(), QColor(0xff, 0x9f, 0x43));
    p.end();
    QLabel *icon_label = new QLabel;
    icon_label->setPixmap(icon);
    v->addWidget(icon_label, 0, Qt::AlignHCenter);
    v->addSpacing(28);

    QLabel *title_label = new QLabel(title);
    title_label->setObjectName("title");
    v->addWidget(title_label, 0, Qt::AlignHCenter);
    v->addSpacing(18);

    QLabel *body_label = new QLabel(body);
    body_label->setObjectName("body");
    body_label->setWordWrap(true);
    body_label->setAlignment(Qt::AlignHCenter);
    v->addWidget(body_label);
    v->addSpacing(50);

    QHBoxLayout *buttons = new QHBoxLayout;
    buttons->setSpacing(30);
    QPushButton *cancel_btn = new QPushButton(cancel);
    QPushButton *confirm_btn = new QPushButton(confirm);
    confirm_btn->setObjectName("confirm_btn");
    buttons->addWidget(cancel_btn);
    buttons->addWidget(confirm_btn);
    v->addLayout(buttons);
    QObject::connect(cancel_btn, &QPushButton::clicked, this, &QDialog::reject);
    QObject::connect(confirm_btn, &QPushButton::clicked, this, &QDialog::accept);

    QVBoxLayout *outer = new QVBoxLayout(this);
    outer->setContentsMargins(380, 0, 380, 0);
    outer->addStretch(1);
    outer->addWidget(box);
    outer->addStretch(1);
  }
};

// card·plannerd가 시작할 때만 읽는 값: 시동 중이면 onroad를 다시 시작해 바로 적용, 인게이지 중이면 먼저 묻는다
void CommunityPanel::restartOnChange(ParamControl *toggle, const QString &param) {
  toggle->setCheck([=](bool) {
    return !uiState()->engaged() ||
           RestartWarningDialog(tr("openpilot will disengage"), tr("Applying this restarts openpilot. Apply now?"),
                                tr("Cancel"), tr("Restart"), this).exec();
  });
  QObject::connect(toggle, &ParamControl::toggleFlipped, [=](bool state) {
    if (uiState()->scene.started && params.getBool(param.toStdString()) == state) {
      params.putBool("OnroadCycleRequested", true);
    }
  });
}

void CommunityPanel::showEvent(QShowEvent *event) {
  updateToggles();
}

void CommunityPanel::updateToggles() {
  //auto op_control = toggles["CruiseStateControl"];
  //op_control->setEnabled(params.getBool("SccOnBus2"));
  //op_control->refresh();
}

SelectCar::SelectCar(QWidget* parent): QWidget(parent) {

  QVBoxLayout* main_layout = new QVBoxLayout(this);
  main_layout->setMargin(20);
  main_layout->setSpacing(20);

  // Back button
  QPushButton* back = new QPushButton(tr("Back"));
  back->setObjectName("back_btn");
  back->setFixedSize(500, 100);
  connect(back, &QPushButton::clicked, [=]() { emit backPress(); });
  main_layout->addWidget(back, 0, Qt::AlignLeft);

  QListWidget* list = new QListWidget(this);
  list->setStyleSheet("QListView {padding: 40px; background-color: #262b31; border-radius: 26px; height: 140px;} QListView::item{height: 100px} QListView::item:selected{background-color: #f4c21b; color: #22272d; border-radius: 16px;}");
  //list->setAttribute(Qt::WA_AcceptTouchEvents, true);
  QScroller::grabGesture(list->viewport(), QScroller::LeftMouseButtonGesture);
  list->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);

  list->addItem(tr("[ Not selected ]"));

  QStringList items = get_list(Params().getParamPath("SupportedCars").c_str());
  list->addItems(items);
  list->setCurrentRow(0);

  QString selected = QString::fromStdString(Params().get("SelectedCar_v2"));

  int index = 0;
  for(QString item : items) {
    if(selected == item) {
        list->setCurrentRow(index + 1);
        break;
    }
    index++;
  }

  QObject::connect(list, QOverload<QListWidgetItem*>::of(&QListWidget::itemClicked),
    [=](QListWidgetItem* item){

    if(list->currentRow() == 0)
        Params().remove("SelectedCar_v2");
    else
        Params().put("SelectedCar_v2", list->currentItem()->text().toStdString());

    emit selectedCar();
    });

  main_layout->addWidget(list);
}
