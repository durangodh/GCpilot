#include "selfdrive/ui/qt/offroad/hud_panel.h"

#include <algorithm>
#include <cmath>
#include <utility>

#include <QAbstractItemView>
#include <QComboBox>
#include <QDateTime>
#include <QDialog>
#include <QFile>
#include <QHBoxLayout>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QListView>
#include <QProcess>
#include <QScroller>
#include <QUuid>
#include <QVBoxLayout>

#include "selfdrive/ui/qt/qt_window.h"
#include "selfdrive/ui/qt/widgets/input.h"
#include "selfdrive/ui/qt/widgets/scrollview.h"
#include "selfdrive/ui/ui.h"

// written by s20/hud/remote_hud.py once a second: {"t": unix time, "connected": bool, "ip": "..."}
static const char *HUD_STATUS_FILE = "/dev/shm/s20hud.json";

static int param_int(Params &params, const std::string &key, int fallback) {
  std::string v = params.get(key);
  if (v.empty()) v = params.getKeyDefaultValue(key).value_or("");
  bool ok = false;
  double n = QString::fromStdString(v).trimmed().toDouble(&ok);
  return ok ? (int)std::lround(n) : fallback;
}

HudChoice::HudChoice(const QString &param, const QString &title, const QString &desc,
                     const std::vector<QString> &labels, const std::vector<int> &values)
    : MultiButtonControl(title, desc, "", labels, 160), key(param.toStdString()), values(values) {
  QObject::connect(this, QOverload<int>::of(&MultiButtonControl::buttonClicked), [=](int id) {
    if (id >= 0 && id < (int)this->values.size()) {
      params.put(key, std::to_string(this->values[id]));
    }
  });
  refresh();
}

void HudChoice::refresh() {
  int v = param_int(params, key, values.empty() ? 0 : values[0]);
  auto it = std::find(values.begin(), values.end(), v);
  if (it != values.end()) {
    setCheckedButton((int)(it - values.begin()));
  } else if (!values.empty() && v > values.back()) {
    setCheckedButton((int)values.size() - 1);  // a stored value above the choices reads as the last
  }
}

void HudChoice::showEvent(QShowEvent *e) {
  MultiButtonControl::showEvent(e);
  refresh();
}

HudStepper::HudStepper(const QString &param, const QString &title, const QString &desc, int step, const QString &unit, int lo, int hi,
                       int div)
    : AbstractControl(title, desc, ""), key(param.toStdString()), step(step), lo(lo), hi(hi), div(div), unit(unit) {
  const QString btn_style = R"(
    QPushButton {
      font-size: 52px;
      font-weight: 600;
      color: #eef1f4;
      background-color: #262b31;
      border-radius: 18px;
    }
    QPushButton:pressed {
      background-color: #3a4149;
    }
  )";
  minus = new QPushButton("−", this);
  plus = new QPushButton("+", this);
  for (auto b : {minus, plus}) {
    b->setFixedSize(120, 96);
    b->setStyleSheet(btn_style);
  }
  label = new QLabel(this);
  label->setAlignment(Qt::AlignCenter);
  label->setMinimumWidth(260);
  label->setStyleSheet(controlValueStyle());
  hlayout->addWidget(minus, 0, Qt::AlignVCenter);
  hlayout->addWidget(label, 0, Qt::AlignVCenter);
  hlayout->addWidget(plus, 0, Qt::AlignVCenter);
  QObject::connect(minus, &QPushButton::clicked, [=]() { change(-this->step); });
  QObject::connect(plus, &QPushButton::clicked, [=]() { change(this->step); });
  refresh();
}

int HudStepper::read() {
  return std::clamp(param_int(params, key, lo), lo, hi);
}

void HudStepper::change(int delta) {
  params.put(key, std::to_string(std::clamp(read() + delta, lo, hi)));
  refresh();
}

void HudStepper::refresh() {
  label->setText((div > 1 ? QString::number(read() / (double)div, 'f', 2) : QString::number(read())) + unit);
}

void HudStepper::showEvent(QShowEvent *e) {
  AbstractControl::showEvent(e);
  refresh();
}

HudPanel::HudPanel(QWidget *parent) : ListWidget(parent) {
  addHeader(tr("Connection"));
  addItem(new ParamControl("S20Hud", tr("HUD phone link"), tr("Sends speed, set speed, lanes, lead car, camera slowdowns, route guidance and the map to the Remote HUD app on the HUD phone (UDP 7210, pictures TCP 7211). The HUD app finds it by itself on the same Wi-Fi or hotspot."), "", this));
  status = new LabelControl(tr("HUD connection"), "");
  addItem(status);
  addItem(new HudChoice("S20NaviApp", tr("Nav app"), tr("The nav app whose guidance is used. Auto: the one that is sending."), {tr("Off"), tr("TMAP"), tr("NAVER"), tr("Kakao"), tr("Auto")}, {0, 1, 2, 3, 4}));
  addHeader(tr("HUD screen"));
  addItem(new HudStepper("EonClusterHudMapScaleTmap", tr("Navi mode map size · TMAP"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudStepper("EonClusterHudMapScaleNaver", tr("Navi mode map size · NAVER"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudStepper("EonClusterHudMapScaleKakao", tr("Navi mode map size · Kakao"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudChoice("EonClusterHudInfoBox", tr("Info box"), tr("Right of the driving panel: HUD info (temperature, CPU, TPMS, limit) / drive summary (time, distance, speed, auto share, hard accel/brake). Warning popups show over either."), {tr("HUD info"), tr("Summary")}, {1, 2}));
  addItem(new HudChoice("EonClusterHudRadarInfo", tr("Lead car info"), tr("Hidden / relative speed / distance + relative speed"), {tr("Hidden"), tr("Rel. speed"), tr("Dist.+speed")}, {0, 3, 4}));
  addItem(new ParamControl("EonClusterHudNavRoute", tr("Nav route line"), tr("Shows the nav route as a see-through line, only near the car and where it matches the model's path."), "", this));
  addItem(new HudChoice("EonClusterHudJunction", tr("Junction view"), tr("TMAP's junction photo and arrival bar: off / photo only / photo + arrival, minutes and km bar"), {tr("Off"), tr("Photo"), tr("Photo+bar")}, {0, 1, 2}));
  addItem(new ParamControl("EonClusterHudTmapIcon", tr("TMAP turn picture"), tr("Off (default): the app's own arrow. On: TMAP's compact picture (arrow + distance + road name banner, may look like a black box or doubled)."), "", this));
  addItem(new HudChoice("EonClusterHudLanguage", tr("Language"), tr("The HUD app's text"), {tr("Korean"), QString("English")}, {0, 1}));
  addHeader(tr("Brightness and theme"));
  addItem(new HudStepper("EonClusterHudBrightness", tr("Brightness"), tr("0 = day/night auto, 1-100 fixed"), 5, "", 0, 100));
  addItem(new HudStepper("EonClusterHudDayBrightness", tr("Day brightness"), tr("With auto brightness (0), 7 am to 7 pm"), 5, "", 1, 100));
  addItem(new HudStepper("EonClusterHudNightBrightness", tr("Night brightness"), tr("With auto brightness (0), 7 pm to 7 am"), 5, "", 1, 100));
  addItem(new HudChoice("EonClusterHudTheme", tr("Theme"), tr("Auto: follows the map background (by the time when it cannot tell) / dark / light"), {tr("Auto"), tr("Dark"), tr("Light")}, {0, 1, 2}));
  addHeader(tr("Driving view"));
  addItem(new ParamControl("EonClusterHudGuardrail", tr("Guardrails"), tr("Drawn only on the road edges the model sees. None without edges."), "", this));
  addItem(new HudStepper("EonClusterHudHaze", tr("Distance haze"), tr("How much the horizon fades into the background (0 off, default 55)"), 5, " %", 0, 100));
  addItem(new HudStepper("EonClusterHudRoadZ", tr("Hills strength"), tr("100 = as the model, 0 = flat, negative = upside down (-100 if uphill looks like a dip)"), 10, " %", -300, 300));
  addItem(new HudStepper("EonClusterHudPitchDyn", tr("Body pitch"), tr("How much the horizon follows the car pitching on accel, braking and bumps (0 off, default 60)"), 10, " %", 0, 200));
  addItem(new HudStepper("EonClusterHudViewPitch", tr("Horizon trim"), tr("In 0.1°. + moves the road down, - up. Match the real vanishing point while stopped."), 1, " ×0.1°", -50, 50));
  addHeader(tr("Screen direction"));
  addItem(new HudChoice("EonClusterHudOrientation", tr("Rotation"), tr("How the HUD phone is mounted"), {tr("Normal"), tr("180°")}, {0, 2}));
  addItem(new ParamControl("EonClusterHudMirror", tr("Mirror"), tr("For a windshield reflection: flips the whole screen left to right."), "", this));
  addItem(new ParamControl("EonClusterHudPathFlip", tr("Flip driving view"), tr("Flips only the driving scene (path, lanes, cars, background, guardrails), not the text."), "", this));
  addHeader(tr("Performance"));
  addItem(new HudStepper("EonClusterHudFps", tr("HUD FPS"), tr("Driving data send and HUD render rate. 10 recommended, 0 = screen paused (link kept)"), 1, "", 0, 15));
  addItem(new HudStepper("EonClusterHudMapFps", tr("Map FPS"), tr("Nav map receive and send rate. 3 recommended, 2 lightest, 5 smoothest"), 1, "", 2, 5));
  addItem(new HudStepper("EonClusterHudJpegQuality", tr("JPEG quality"), tr("Quality of the screen the HUD app makes. 55 recommended, 60 sharper"), 5, "", 20, 95));
  // GC pilot: g_blinker's stock HUD turn-by-turn on the Genesis DH M-CAN (s20/hud/mcan_hud.py)
  addHeader(tr("Stock HUD (M-CAN)"));
  addItem(new ParamControl("McanHudTbt", tr("Stock HUD turn-by-turn (M-CAN)"), tr("Sends the nav app's turn-by-turn (arrow, distance, direction), speed cameras and the distance bar to the car's own HUD. Needs a low-speed (fault-tolerant) to high-speed CAN converter between the panda and the car's M-CAN: do not turn it on without one. Leave the car's own navigation without a destination. Applies from the next drive start."), "", this));
  addItem(new ParamControl("McanHudCameraText", tr("Camera distance text"), tr("Shows the distance left, like 카메라350m, 후면단속300m, 구간3.2km 89 (the section's average speed). Off: only the rear and section enforcement text."), "", this));
  addItem(new ParamControl("McanHudClock", tr("Clock"), tr("A clock (오후 3:25) in place of the direction text, only on straights with 1 km or more to the next guidance and while stopped."), "", this));
  addItem(new ParamControl("McanHudEta", tr("Arrival time"), tr("On straights with 1 km or more to the next guidance, the arrival time (도착 오후 3:40) instead of the direction name. Off: as the clock setting."), "", this));
  addItem(new ParamControl("McanHudSignalTime", tr("Signal time left"), tr("While stopped at a red light with signal data (C-ITS) from the nav app, the time left (신호 23초)."), "", this));
  addItem(new ParamControl("McanHudSignalStopGo", tr("Signal stop / go"), tr("신호 정지 while openpilot stops for a red light, 신호 출발 for 2 s as it moves off at the green one."), "", this));
  addItem(new ParamControl("McanHudLeadGo", tr("Lead car departed"), tr("While stopped, 앞차 출발 when the car ahead moves off and this car stays (up to 10 s)."), "", this));

  timer = new QTimer(this);
  QObject::connect(timer, &QTimer::timeout, this, &HudPanel::updateStatus);
  updateStatus();
}

void HudPanel::showEvent(QShowEvent *e) {
  ListWidget::showEvent(e);
  updateStatus();
  timer->start(1000);
}

void HudPanel::hideEvent(QHideEvent *e) {
  ListWidget::hideEvent(e);
  timer->stop();
}

void HudPanel::updateStatus() {
  if (!status) return;
  if (!params.getBool("S20Hud")) {
    status->setText(tr("Off"));
    return;
  }
  QFile f(HUD_STATUS_FILE);
  QJsonObject st;
  if (f.open(QIODevice::ReadOnly)) {
    st = QJsonDocument::fromJson(f.readAll()).object();
  }
  const double age = QDateTime::currentMSecsSinceEpoch() / 1000.0 - st.value("t").toDouble(0);
  if (st.isEmpty() || age > 5.0) {
    status->setText(tr("Not running"));
  } else if (st.value("connected").toBool()) {
    status->setText(tr("Connected: %1").arg(st.value("ip").toString()));
  } else {
    status->setText(tr("Looking for the HUD app (same Wi-Fi or hotspot? HUD app running?)"));
  }
}

CruisePanel::CruisePanel(QWidget *parent) : ListWidget(parent) {
  addHeader(tr("Auto resume"));
  addItem(new LabelControl(tr("When it works"), "", tr("With SCC on bus 2 and openpilot cruise control. Only after cruise was started with SET or RES in this drive; CANCEL or cruise main off stops it until the next SET or RES.")));
  addItem(new HudChoice("AutoResumeFromGas", tr("Resume with the gas"), tr("After the brake turned cruise off, pressing the gas at or above the speed below brings it back (wheel under 20°). Tap: a quick press under 0.6 s brings it back too. Also allows the resume after brake then gas: when cruise was on before the brake and the gas is released within 15 s with a lead car 0.8 s to 60 m ahead, it comes back at the set speed."), {tr("Off"), tr("On"), tr("On + tap")}, {0, 1, 2}));
  addItem(new HudChoice("AutoResumeFromGasSpeedMode", tr("Resume speed"), tr("Current: the speed now / Set speed: the set speed before the brake / Lead: that set speed when following a lead car at least as fast within 60 m, else the speed now"), {tr("Current"), tr("Set speed"), tr("Lead")}, {0, 1, 2}));
  addItem(new HudStepper("AutoGasTokSpeed", tr("Resume with the gas from"), tr("The gas brings cruise back only at or above this speed. Default 30"), 5, " km/h", 5, 60));
  addItem(new HudStepper("AutoGasTapSpeedIncrement", tr("Gas pedal tap (km/h)"), tr("With cruise on, a quick press and release of the gas (under 0.6 s) raises the set speed by this much. 0: off. Default 5"), 5, " km/h", 0, 30));
  addItem(new ParamControl("AutoGasResumeGuard", tr("Resume guard"), tr("No resume with the gas while a blinker is on or a lead car is closer than 0.8 s (at least 5 m)."), "", this));
  addItem(new ParamControl("AutoResumeFromBrakeRelease", tr("Resume on brake release"), tr("Releasing the brake brings cruise back at the resume speed when the speed is at or above the speed below, with no lead car or one further than the distance below (wheel under 20°)."), "", this));
  addItem(new HudStepper("AutoResumeFromBrakeCarSpeed", tr("Brake release resume from"), tr("Default 30"), 5, " km/h", 5, 60));
  addItem(new HudStepper("AutoResumeFromBrakeReleaseDist", tr("Brake release lead distance"), tr("The lead car must be further than this. Default 10"), 2, " m", 2, 50));
  addItem(new ParamControl("AutoCruiseOnLead", tr("Cruise on near a lead car"), tr("With cruise off and both pedals released while moving: cruise comes back when the lead car is too close to stop behind gently (at 1.5 m/s² with 4 m to spare) or closer than the distance below (wheel under 70°). Only after SET or RES in this drive. Off by default."), "", this));
  addItem(new HudStepper("CruiseOnDist", tr("Cruise on distance"), tr("Cruise on near a lead car also comes on when the lead car is closer than this. Default 4.00 m"), 50, " m", 0, 2500, 100));

  addHeader(tr("Road speed limit"));
  addItem(new HudStepper("AutoSpeedUptoRoadSpeedLimit", tr("Speed up to the road limit"), tr("Following a lead car within 60 m that goes faster than the set speed - 5 km/h, the set speed goes up to the nav app's road limit x this %. The brake pauses it until the gas is pressed or the car stops. 0: off (default)"), 10, " %", 0, 200));
  addItem(new HudStepper("AutoRoadSpeedAdjust", tr("When the road limit changes"), tr("-1: the set speed becomes the new road limit + the offset below (offset -1: road limit x camera speed %) / 0: kept / 1~100: how far toward a lower road limit it goes (50: halfway). A higher road limit leaves it. Needs the speed up above on. Default 0"), 10, " %", -1, 100));
  addItem(new HudStepper("AutoRoadSpeedLimitOffset", tr("Road limit offset"), tr("RES after the brake brings the road limit + this back (and with -1 above, the new road limit + this). -1: off (default). Needs the speed up above on."), 1, " km/h", -1, 100));

  addHeader(tr("Speed cameras and bumps"));
  addItem(new ParamControl("S20NaviSpeedCtrl", tr("Slow down for cameras and bumps"), tr("Lowers the cruise speed for speed cameras, speed bumps and section enforcement from the nav app (openpilot longitudinal only)."), "", this));
  addItem(new HudStepper("AutoNaviSpeedBumpSpeed", tr("Speed bump speed"), tr("Default 35"), 5, " km/h", 10, 60));
  addItem(new HudStepper("AutoNaviSpeedSafetyFactor", tr("Camera speed"), tr("% of the camera or section limit to slow to. Default 105"), 1, " %", 80, 120));
  addItem(new HudStepper("AutoNaviSpeedCtrlEnd", tr("At the limit before the camera"), tr("Seconds before the camera to be at its speed. Default 6"), 1, tr(" s"), 3, 20));
  // the steady deceleration toward a camera or bump (s20/navi/speed.py): smaller starts slowing earlier and softer
  addItem(new HudStepper("AutoNaviSpeedDecelRate", tr("Camera slowdown strength"), tr("Smaller starts slowing earlier and softer. Default 1.20"), 5, " m/s²", 20, 300, 100));
  // a rear camera photographs from behind: its limit is kept this far after passing it (s20/navi/speed.py, the reference's)
  addItem(new HudStepper("AutoNaviRearCameraHoldDistance", tr("Keep after a rear camera"), tr("Keeps a rear camera's speed this far after passing it. 0: not kept. Default 100"), 10, " m", 0, 300));

}

// GC pilot: UI panel, g_blinker's UI settings (driving screen)
UiPanel::UiPanel(QWidget *parent) : ListWidget(parent) {
  addHeader(tr("Driving screen"));
  addItem(new ParamControl("S20GlbOnroad", tr("New driving screen"), tr("On: the driving screen with the left info panel, the navi panel and the map. Off: the previous screen."), "", this));
  addItem(new ParamControl("S20ShowLeftHud", tr("Left HUD panel"), tr("On: shows the left panel with the speed, set speed, speed limit, speed camera, tyre pressures, cruise gap and device state."), "", this));
  addItem(new ParamControl("S20ShowNaviPanel", tr("Right navi panel"), tr("On: shows the bottom right panel with the turn, arrival time and remaining distance while the nav app has a route."), "", this));
  addItem(new ParamControl("ShowKModelMap", tr("Mapbox map"), tr("On: the map the K-model Nav sees (drawn from Mapbox; shown in colors: roads gray, route blue, the car yellow) between the top right badge and the navi panel, while that model drives and a map key is saved."), "", this));
  addItem(new ParamControl("ShowGearAnimation", tr("Gear popup animation"), tr("On: a new gear pops up in the middle of the screen."), "", this));
  auto *status_color = new ParamControl("ShowPathStatusColor", tr("Path status colour"), tr("On: no lead green, behind a lead yellow, accelerating orange, disengaged black (slowing shows red on the border's top half). Off: blue."), "", this);
  status_color->showDescription();
  addItem(status_color);
  addItem(new ParamControl("SoundEngageOnly", tr("Engage sounds only"), tr("On: only the engage and disengage sounds play. Every other sound is silent, warnings too, such as take control now or the driver monitoring warning (the recording voice still plays): watch the screen."), "", this));
}

NooPanel::NooPanel(QWidget *parent) : ListWidget(parent) {
  // the reference's auto turn control (s20/navi/atc.py from the nav app's guide, the lane change helper in modeld)
  addHeader(tr("Auto turn control (ATC)"));
  // on / off with its mode under it (on request), the reference's AutoTurnControl 1 / 3 / 2 (s20/navi/params_extra.py atc_mode)
  auto atc = new ParamControl("AutoTurnControl", tr("Auto turn control"), tr("With the nav app's route: from about 160-350 m before a turn or fork (by the road limit) the car changes lanes toward it (with the lane change settings of the Options panel) and from about 43-60 m before a turn steers into it. Steering the wheel the other way before a fork cancels it for that fork. Default Off"), "", this);
  addItem(atc);
  atcMode = new HudChoice("AutoTurnControlMode", tr("ATC mode"), tr("Steer only: lane changes and turns, no slowdown. Speed only: slows down for the turn (the turn speed below), no steering. Steer+speed: both. Default Steer+speed"), {tr("Steer only"), tr("Speed only"), tr("Steer+speed")}, {0, 1, 2});
  addItem(atcMode);
  atcMode->setVisible(params.getBool("AutoTurnControl"));
  QObject::connect(atc, &ToggleControl::toggleFlipped, [=](bool on) { atcMode->setVisible(on); });
  addItem(new HudStepper("AutoTurnControlSpeedTurn", tr("Turn speed"), tr("Speed for turns (with Speed only or Steer+speed). Forks on a motorway keep at least 80% of the approach speed (at least 50 km/h), other forks and tollgates slow to the road limit. 0: no turn slowdown. Default 20"), 5, " km/h", 0, 100));
  addItem(new HudStepper("AutoTurnControlTurnEnd", tr("Turn slowdown timing"), tr("The turn speed is reached this many seconds of driving before the turn. The slowdown strength is fixed at 1.2 m/s². Default 6"), 1, tr(" s"), 0, 30));
  addItem(new HudChoice("AtcLaneChangeSpeedMin", tr("ATC lane change speed"), tr("The lowest speed for a lane change toward a turn or fork of the route (the lever, the remote and voice keep the lane change speed of the Options panel). Default 30 km/h"), {"10", "20", "30", "40", "50", "60"}, {10, 20, 30, 40, 50, 60}));

  // GC pilot: g_blinker's Genesis DH B-CAN ESP32 blinker (s20/glb/bcan_blinker.py)
  addHeader(tr("ESP32 blinker (B-CAN)"));
  addItem(new ParamControl("DhBcanBlinker", tr("ESP32 blinker"), tr("When openpilot changes lanes on its own (not from the lever), asks the ESP32 on the B-CAN (on the phone's hotspot, 2.4 GHz) for one stock one-touch tap: the exterior lamps flash 5 times. Lane changes started with the lever are left alone."), "", this));
  addItem(new ParamControl("DhBcanBlinkerCancel", tr("Stop after the lane change"), tr("Once the car is over the line (lane lines, else 2 s after the start), the ESP32 taps the other way briefly to end the remaining one-touch flashes. Needs ESP32 firmware 2026-11-15 or later."), "", this));
  addItem(new ParamControl("DhBcanBlinkerHold", tr("Hold the blinker"), tr("A blink request keeps that side blinking until the other side is asked, the driver uses the lever, the lane change ends (with the setting above) or 3 minutes pass. Off: one-touch, 5 flashes. Needs ESP32 firmware 2026-11-16 or later."), "", this));
  // the reference's model desire lamp (ModelDesireIndicator, needs its AutoBlinkerControl on: the lane change helper
  // in modeld then watches the model), out through the ESP32 (s20/glb/model_lamp.py)
  auto model_lamp = new ParamControl("ModelDesireIndicator", tr("Model blinker (test)"), tr("Only while the K-model Nav drives: while openpilot steers, turns on the blinker on its own when the driver has not: when the model is already turning (from 10 km/h, held until the wheel comes back), and when the model predicts a lane change toward a free side (from 30 km/h, held while it lasts). The lamp only; it never starts a lane change. Wrong lamps are possible. Needs the ESP32 blinker and Hold the blinker. Default Off"), "", this);
  addItem(model_lamp);
  QObject::connect(model_lamp, &ToggleControl::toggleFlipped, [=](bool on) {
    params.put("AutoBlinkerControl", on ? "1" : "0");
  });
  blinkerStatus = new LabelControl(tr("ESP32 link"), "");
  addItem(blinkerStatus);


  // GC pilot: g_blinker's Bluetooth remote (s20/glb/bt_remote.py): its lane buttons ask the lane change helper for a
  // lane change (the reference's remote lane command) and, with the ESP32, the car's blinker
  addHeader(tr("Bluetooth remote"));
  addItem(new ParamControl("BtRemoteEnabled", tr("Bluetooth remote"), tr("A Bluetooth remote paired with the phone asks for lane changes (with the lane change settings of the Options panel) and turns the auto turn control on or off. With the ESP32 blinker on, its lane buttons also turn on the car's blinker. Turning it on also turns on the phone's Bluetooth."), "", this));
  auto pair = new ButtonControl(tr("Pair the remote"), tr("OPEN"), tr("Opens the phone's Bluetooth settings to pair the remote (turn the setting above on first). Only offroad or stopped in P. The settings close by themselves after 3 minutes."));
  addItem(pair);
  QObject::connect(pair, &ButtonControl::clicked, [=]() {
    if (!remoteLearningAllowed()) {
      ConfirmationDialog::alert(tr("Stop in P first."), this);
      return;
    }
    const QStringList android = {"-n", "chroot", "/proc/1/root", "/system/bin/am"};
    if (!QProcess::startDetached("sudo", android + QStringList{"start", "-a", "android.settings.BLUETOOTH_SETTINGS"})) {
      ConfirmationDialog::alert(tr("Could not open the Bluetooth settings."), this);
      return;
    }
    QTimer::singleShot(180000, [android]() {
      QProcess::startDetached("sudo", android + QStringList{"force-stop", "com.android.settings"});
    });
  });
  auto learnButton = new ButtonControl(tr("Remote buttons"), tr("LEARN"), tr("Pick a function and a press type, then press a remote button to assign it. Only offroad or stopped in P. The first learned button fixes which Bluetooth device may send commands."));
  addItem(learnButton);
  QObject::connect(learnButton, &ButtonControl::clicked, this, &NooPanel::learnRemote);
  remoteStatus = new LabelControl(tr("Remote"), "");
  addItem(remoteStatus);

  timer = new QTimer(this);
  QObject::connect(timer, &QTimer::timeout, this, &NooPanel::updateStatus);
  updateStatus();
}

void NooPanel::showEvent(QShowEvent *e) {
  ListWidget::showEvent(e);
  atcMode->setVisible(params.getBool("AutoTurnControl"));
  updateStatus();
  timer->start(1000);
}

void NooPanel::hideEvent(QHideEvent *e) {
  ListWidget::hideEvent(e);
  timer->stop();
}

bool NooPanel::remoteLearningAllowed() {
  if (params.getBool("IsOffroad")) return true;
  const SubMaster &sm = *(uiState()->sm);
  if (!sm.alive("carState") || !sm.valid("carState")) return false;
  const auto car = sm["carState"].getCarState();
  return car.getCanValid() && car.getStandstill() && car.getGearShifter() == cereal::CarState::GearShifter::PARK;
}

// g_blinker's button learning dialog: BtRemoteLearn "action|gesture|nonce" -> bt_remote assigns the next press
// (BtRemoteMapping, BtRemoteDevice) and reports in BtRemoteStatus. Only the commands the phone ROM uses.
void NooPanel::learnRemote() {
  if (!remoteLearningAllowed()) {
    ConfirmationDialog::alert(tr("Stop in P first."), this);
    return;
  }
  QDialog dialog(this);
  dialog.setStyleSheet(
      "QDialog { background-color: #202020; }"
      "QLabel, QComboBox, QPushButton { color: white; font-size: 48px; }"
      "QComboBox { min-height: 110px; padding: 8px 20px; background-color: #333333; combobox-popup: 0; }"
      // the drop-down list: dark like the box, or its white text sits on Qt's white list
      "QComboBox QAbstractItemView { background-color: #333333; color: white; font-size: 48px; outline: 0;"
      " border: 2px solid #555555; selection-background-color: #555555; selection-color: white; }"
      "QComboBox QAbstractItemView::item { min-height: 110px; padding: 0 20px; }"
      // a scroll bar a finger can hold (g_blinker: 100 px wide, handle at least 150 px)
      "QComboBox QAbstractItemView QScrollBar:vertical { width: 100px; background: #333333; }"
      "QComboBox QAbstractItemView QScrollBar::handle:vertical { min-height: 150px; background: #888888;"
      " border-radius: 10px; }"
      "QComboBox QAbstractItemView QScrollBar::add-line:vertical,"
      " QComboBox QAbstractItemView QScrollBar::sub-line:vertical { height: 0px; }"
      "QPushButton { border-radius: 12px; background-color: #333333; }"
      "QPushButton:pressed { background-color: #555555; }"
      "QPushButton:disabled { color: #888888; }");
  auto layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(60, 50, 60, 50);
  layout->setSpacing(30);
  auto title = new QLabel(tr("Remote buttons"), &dialog);
  title->setStyleSheet("font-size: 64px; font-weight: 600;");
  layout->addWidget(title);
  // the lists, status and assigned buttons scroll with a finger between the fixed title and buttons (g_blinker):
  // five or more assigned buttons ran past the screen's bottom
  auto content = new QWidget(&dialog);
  auto body = new QVBoxLayout(content);
  body->setContentsMargins(0, 0, 0, 0);
  body->setSpacing(30);
  auto scroll = new ScrollView(content, &dialog);
  // ScrollView's own sheet (transparent background, every child) would clear the lists' dark boxes
  content->setObjectName("remoteBody");
  scroll->setStyleSheet("QScrollArea, QWidget#qt_scrollarea_viewport, QWidget#remoteBody "
                        "{ background-color: transparent; border: none; }");
  scroll->viewport()->setAutoFillBackground(false);  // else Qt fills it light gray behind the texts
  content->setAutoFillBackground(false);
  layout->addWidget(scroll, 1);
  // a QListView takes the ::item height above; its popup frame is white too unless styled here
  auto darkList = [](QComboBox *box) {
    box->setView(new QListView(box));
    box->view()->parentWidget()->setStyleSheet("background-color: #333333;");
  };
  auto actions = new QComboBox(&dialog);
  // g_blinker's 12 remote functions, in its order (voice first)
  const std::pair<QString, const char *> remoteActions[] = {
    {tr("Voice assistant (AI)"), "voice"},
    {tr("RES / speed +1"), "res"}, {tr("SET / speed -1"), "set"},
    {tr("Following distance"), "gap"}, {tr("Cancel ACC"), "cancel"},
    {tr("Lane change left"), "lane_left"}, {tr("Lane change right"), "lane_right"},
    {tr("RES long / +10"), "res_long"}, {tr("SET long / -10"), "set_long"},
    {tr("TMAP / NAVER switch"), "nav_toggle"}, {tr("HUD info box switch"), "hud_box"},
    {tr("Auto turn control on / off"), "noo_toggle"}};
  for (const auto &[label, command] : remoteActions) actions->addItem(label, command);
  darkList(actions);
  // 6 rows open (8 of these 110 px rows are taller than the space below the box); the rest scroll with a finger.
  // combobox-popup: 0 above makes Qt keep this count and show the scroll bar.
  actions->setMaxVisibleItems(6);
  actions->view()->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
  QScroller::grabGesture(actions->view()->viewport(), QScroller::LeftMouseButtonGesture);
  body->addWidget(actions);
  auto gestures = new QComboBox(&dialog);
  gestures->addItem(tr("Short press"), "short");
  gestures->addItem(tr("Long press"), "long");
  gestures->addItem(tr("Double press"), "double");
  darkList(gestures);
  body->addWidget(gestures);
  auto status = new QLabel(tr("LEARN waits 45 s for a remote button."), &dialog);
  status->setWordWrap(true);
  body->addWidget(status);
  auto saved = new QLabel(&dialog);
  saved->setWordWrap(true);
  saved->setStyleSheet("color: #aaaaaa; font-size: 40px;");
  body->addWidget(saved);
  body->addStretch();
  auto showSaved = [&]() {
    const auto object = QJsonDocument::fromJson(QByteArray::fromStdString(params.get("BtRemoteMapping"))).object();
    QStringList rows;
    for (auto it = object.begin(); it != object.end(); ++it) rows << it.key() + " → " + it.value().toString();
    saved->setText(rows.isEmpty() ? tr("No buttons assigned") : tr("Assigned:") + "\n" + rows.join("\n"));
  };
  showSaved();
  auto buttons = new QHBoxLayout();
  buttons->setSpacing(30);
  layout->addLayout(buttons);
  auto learn = new QPushButton(tr("LEARN"), &dialog);
  auto clear = new QPushButton(tr("Clear all"), &dialog);
  auto close = new QPushButton(tr("Close"), &dialog);
  for (auto b : {learn, clear, close}) {
    b->setFixedHeight(130);
    buttons->addWidget(b, 1);
  }
  QObject::connect(close, &QPushButton::clicked, &dialog, &QDialog::accept);
  QString request;
  QDateTime started;
  QObject::connect(clear, &QPushButton::clicked, &dialog, [&]() {
    if (!ConfirmationDialog::confirm(tr("Clear the remote and all its buttons?"), tr("Clear"), &dialog)) return;
    params.remove("BtRemoteLearn");
    params.remove("BtRemoteDevice");
    params.remove("BtRemoteMapping");
    request.clear();
    status->setText(tr("Cleared. Pick a function and learn again."));
    showSaved();
  });
  QObject::connect(learn, &QPushButton::clicked, &dialog, [&]() {
    if (!remoteLearningAllowed()) {
      status->setText(tr("Stop in P first."));
      return;
    }
    request = actions->currentData().toString() + "|" + gestures->currentData().toString() + "|" +
              QUuid::createUuid().toString(QUuid::WithoutBraces).remove('-');
    params.remove("BtRemoteStatus");
    params.put("BtRemoteLearn", request.toStdString());
    started = QDateTime::currentDateTimeUtc();
    status->setText(tr("Press the remote button."));
  });
  QTimer poll(&dialog);
  QObject::connect(&poll, &QTimer::timeout, &dialog, [&]() {
    const bool allowed = remoteLearningAllowed();
    learn->setEnabled(allowed && request.isEmpty());
    clear->setEnabled(allowed);
    const QString detail = QString::fromStdString(params.get("BtRemoteStatus"));
    if (!allowed) {
      if (!request.isEmpty()) {
        params.remove("BtRemoteLearn");
        request.clear();
      }
      status->setText(tr("Stop in P first."));
      return;
    }
    if (request.isEmpty()) return;
    if (params.get("BtRemoteLearn").empty()) {  // bt_remote took the press
      status->setText(detail);
      showSaved();
      request.clear();
    } else if (started.secsTo(QDateTime::currentDateTimeUtc()) >= 45) {
      params.remove("BtRemoteLearn");
      status->setText(tr("No press within 45 s. Last status: %1").arg(detail));
      request.clear();
    } else if (!detail.isEmpty()) {
      status->setText(detail);
    } else if (started.secsTo(QDateTime::currentDateTimeUtc()) >= 2) {
      status->setText(tr("The remote process does not answer."));
    }
  });
  poll.start(250);
  setMainWindow(&dialog);
  dialog.exec();
  if (!request.isEmpty()) params.remove("BtRemoteLearn");
}

void NooPanel::updateStatus() {
  if (remoteStatus) {
    const QString st = QString::fromStdString(params.get("BtRemoteStatus")).section('\n', 0, 0);
    remoteStatus->setText(!params.getBool("BtRemoteEnabled") ? tr("Off") : (st.isEmpty() ? tr("Not running") : st));
  }
  if (blinkerStatus) {
    if (!params.getBool("DhBcanBlinker")) {
      blinkerStatus->setText(tr("Off"));
    } else {
      QFile bf("/dev/shm/dh_bcan_blinker.json");
      QJsonObject bt;
      if (bf.open(QIODevice::ReadOnly)) {
        bt = QJsonDocument::fromJson(bf.readAll()).object();
      }
      const double bage = QDateTime::currentMSecsSinceEpoch() / 1000.0 - bt.value("wall").toDouble(0);
      const int link = bt.value("link").toInt(0);
      if (bt.isEmpty() || bage > 5.0) {
        blinkerStatus->setText(tr("Not running"));
      } else if (link == 2) {
        blinkerStatus->setText(tr("Ready: %1 (%2 dBm)").arg(bt.value("ip").toString()).arg(bt.value("rssi").toInt()));
      } else if (link == 1) {
        blinkerStatus->setText(tr("ESP32 found, no B-CAN"));
      } else if (link == 3) {
        blinkerStatus->setText(tr("B-CAN error"));
      } else {
        blinkerStatus->setText(tr("Looking for the ESP32 (on the phone's hotspot?)"));
      }
    }
  }
}
