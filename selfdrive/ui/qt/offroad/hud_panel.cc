#include "selfdrive/ui/qt/offroad/hud_panel.h"

#include <algorithm>
#include <cmath>

#include <QDateTime>
#include <QFile>
#include <QHBoxLayout>
#include <QJsonDocument>
#include <QJsonObject>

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
  }
}

void HudChoice::showEvent(QShowEvent *e) {
  MultiButtonControl::showEvent(e);
  refresh();
}

HudStepper::HudStepper(const QString &param, const QString &title, const QString &desc, int step, const QString &unit, int lo, int hi)
    : AbstractControl(title, desc, ""), key(param.toStdString()), step(step), lo(lo), hi(hi), unit(unit) {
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
  label->setText(QString::number(read()) + unit);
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
  addItem(new HudChoice("EonClusterHudOutputMode", tr("Output mode"), tr("Driving, map and system / live debug / phone remote (phone status check)"), {tr("Driving"), tr("Debug"), tr("Remote")}, {1, 2, 3}));
  addItem(new HudChoice("EonClusterHudLayoutMode", tr("Layout"), tr("3 panes: driving + map + system info / 2 panes: driving + map only (no right info panel, wider map)"), {tr("3 panes"), tr("2 panes")}, {1, 2}));
  addItem(new HudChoice("EonClusterHudNaviLayout", tr("Navi mode"), tr("Driving: the layout above / Navi: map 8 : driving 2 / Auto: navi mode while guiding, driving mode 5 s after the guidance ends. In navi mode the nav app's map comes wide too."), {tr("Driving"), tr("Navi"), tr("Auto")}, {0, 1, 2}));
  addItem(new HudStepper("EonClusterHudMapScaleTmap", tr("Navi mode map size · TMAP"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudStepper("EonClusterHudMapScaleNaver", tr("Navi mode map size · NAVER"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudStepper("EonClusterHudMapScaleKakao", tr("Navi mode map size · Kakao"), tr("The nav app's own map = 100. Smaller shows more, up to 200. Default 70"), 5, " %", 30, 200));
  addItem(new HudChoice("EonClusterHudScreenMode", tr("Screen mode"), tr("Auto (guidance / drive report) / live debug / drive report always"), {tr("Auto"), tr("Debug"), tr("Report")}, {1, 2, 3}));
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
  addItem(new ParamControl("AutoGasResumeGuard", tr("Resume guard"), tr("No resume with the gas while a blinker is on or a lead car is closer than 0.8 s (at least 5 m)."), "", this));
  addItem(new ParamControl("AutoResumeFromBrakeRelease", tr("Resume on brake release"), tr("Releasing the brake brings cruise back at the resume speed when the speed is at or above the speed below, with no lead car or one further than the distance below (wheel under 20°)."), "", this));
  addItem(new HudStepper("AutoResumeFromBrakeCarSpeed", tr("Brake release resume from"), tr("Default 30"), 5, " km/h", 5, 60));
  addItem(new HudStepper("AutoResumeFromBrakeReleaseDist", tr("Brake release lead distance"), tr("The lead car must be further than this. Default 10"), 2, " m", 2, 50));

  addHeader(tr("Speed cameras and bumps"));
  addItem(new ParamControl("S20NaviSpeedCtrl", tr("Slow down for cameras and bumps"), tr("Lowers the cruise speed for speed cameras, speed bumps and section enforcement from the nav app (openpilot longitudinal only)."), "", this));
  addItem(new HudStepper("AutoNaviSpeedBumpSpeed", tr("Speed bump speed"), tr("Default 35"), 5, " km/h", 10, 60));
  addItem(new HudStepper("AutoNaviSpeedSafetyFactor", tr("Camera speed"), tr("% of the camera or section limit to slow to. Default 105"), 1, " %", 80, 120));
  addItem(new HudStepper("AutoNaviSpeedCtrlEnd", tr("At the limit before the camera"), tr("Seconds before the camera to be at its speed. Default 7"), 1, tr(" s"), 3, 20));

  addHeader(tr("Lane change"));
  addItem(new ParamControl("LaneChangeEnabled", tr("Lane change assist"), tr("With the blinker on, a nudge of the wheel toward it starts the lane change, also with a car in the blind spot. No lane change where the camera sees no lane or a road edge within 2.5 m on that side. Check the lane yourself."), "", this));
  addItem(new HudStepper("AutoLaneChangeSpeed", tr("Lane change from"), tr("Below this speed the blinker does not start a lane change. Default 50"), 10, " km/h", 0, 100));
  addItem(new HudChoice("AutoLaneChangeTimer", tr("Lane change delay"), tr("Starts the lane change by itself this long after the blinker, without a nudge, once per blinker: only with room on that side and no car in the blind spot (and for 2 s after it), else as soon as that clears. Off: only a nudge starts it."), {tr("Off"), "0.1s", "0.5s", "1.0s", "1.5s", "2.0s"}, {0, 1, 2, 3, 4, 5}));
  addItem(new ParamControl("AutoLaneChangeEnabled", tr("Auto lane change"), tr("Starts the lane change by itself 1 s after the blinker, without a nudge. Check the lane yourself."), "", this));
}

// GC pilot: NOO panel, like g_blinker's NOO tab: navigation lane change / turns (s20/glb, modeld) and the ESP32 blinker
NooPanel::NooPanel(QWidget *parent) : ListWidget(parent) {
  addHeader(tr("Navigation lane change and turns"));
  addItem(new ParamControl("NavigationOnOpenpilot", tr("Follow the nav route"), tr("With the nav app's route: steers and slows down for turns and changes lanes one at a time toward the lane for the next turn or exit, only when the camera's current lane, the lane count, the road edge and the blind spot are all clear. While on, lever lane changes keep the lane change settings of the Cruise panel but use this mode's lane checks. With the ESP32 blinker on, the car's blinker shows these turns and lane changes."), "", this));
  addItem(new HudChoice("NooMode", tr("What it does"), tr("All: turn steering, early lane preparation and turn slowdown / No slowdown: turn steering and lane preparation / Lanes: lane preparation only / Slowdown: turn slowdown only (no lane changes)"), {tr("All"), tr("No slowdown"), tr("Lanes"), tr("Slowdown")}, {0, 1, 2, 3}));
  addItem(new HudChoice("LaneChangeNeedTorque", tr("Lane change start"), tr("How a route lane change starts. Off: no route lane changes / Auto: as soon as it is clear / Nudge: the blinker comes on and a nudge of the wheel that way starts it. Lever lane changes are not affected."), {tr("Off"), tr("Auto"), tr("Nudge")}, {-1, 0, 1}));
  addItem(new HudChoice("NooLaneChangeDelay", tr("Route lane change delay"), tr("Time from the blinker to the start of a route lane change. Default 1.0s"), {"0", "0.5s", "1.0s", "1.5s", "2.0s", "3.0s"}, {0, 5, 10, 15, 20, 30}));
  addItem(new HudStepper("NooLaneChangeSpeed", tr("Route lane change from"), tr("Lowest speed for route lane changes. Default 30"), 10, " km/h", 10, 60));
  addItem(new ParamControl("NooTurnPocket", tr("Turn lane at low speed"), tr("The lane for the turn just ahead may also be entered below the speed above, from 10 km/h, after checking the side lane, the road edge and the blind spot. To the left it always needs a nudge that way. Not while braking, steering the other way or off the route."), "", this));
  addItem(new HudStepper("NooTurnSpeed", tr("Turn speed"), tr("Speed for route turns (openpilot longitudinal only). Default 30"), 5, " km/h", 20, 60));
  addItem(new HudStepper("NooTurnEndTime", tr("Turn slowdown timing"), tr("Seconds before the turn to be at the turn speed. Higher: slows down earlier. Default 6"), 1, tr(" s"), 2, 12));
  addItem(new HudStepper("NooHighwayPrepare", tr("Highway exit preparation"), tr("On roads with a limit of 80 km/h or more, the lanes for an exit are prepared from up to this far: 300 m per lane to move plus 200 m. 0: about 350 m. Default 1000"), 100, " m", 0, 2000));
  addItem(new ParamControl("TurnVisionControl", tr("Route curve slowdown"), tr("Slows down before curves of the nav route while following it (openpilot longitudinal only)."), "", this));
  addItem(new HudStepper("MapTurnSpeedFactor", tr("Route curve speed"), tr("% of the speed worked out from the route's curve. Higher: faster through curves. Default 90"), 5, " %", 50, 150));
  addItem(new HudStepper("AutoCurveSpeedLowerLimit", tr("Lowest curve speed"), tr("The curve slowdown does not go below this. Default 30"), 5, " km/h", 5, 80));

  // GC pilot: g_blinker's Genesis DH B-CAN ESP32 blinker (s20/glb/bcan_blinker.py)
  addHeader(tr("ESP32 blinker (B-CAN)"));
  addItem(new ParamControl("DhBcanBlinker", tr("ESP32 blinker"), tr("When openpilot changes lanes on its own (not from the lever), asks the ESP32 on the B-CAN (on the phone's hotspot, 2.4 GHz) for one stock one-touch tap: the exterior lamps flash 5 times. Lane changes started with the lever are left alone."), "", this));
  addItem(new ParamControl("DhBcanBlinkerCancel", tr("Stop after the lane change"), tr("Once the car is over the line (lane lines, else 2 s after the start), the ESP32 taps the other way briefly to end the remaining one-touch flashes. Needs ESP32 firmware 2026-11-15 or later."), "", this));
  addItem(new ParamControl("DhBcanBlinkerHold", tr("Hold the blinker"), tr("A blink request keeps that side blinking until the other side is asked, the driver uses the lever, the lane change ends (with the setting above) or 3 minutes pass. Off: one-touch, 5 flashes. Needs ESP32 firmware 2026-11-16 or later."), "", this));
  blinkerStatus = new LabelControl(tr("ESP32 link"), "");
  addItem(blinkerStatus);

  timer = new QTimer(this);
  QObject::connect(timer, &QTimer::timeout, this, &NooPanel::updateStatus);
  updateStatus();
}

void NooPanel::showEvent(QShowEvent *e) {
  ListWidget::showEvent(e);
  updateStatus();
  timer->start(1000);
}

void NooPanel::hideEvent(QHideEvent *e) {
  ListWidget::hideEvent(e);
  timer->stop();
}

void NooPanel::updateStatus() {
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
