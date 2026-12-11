#include "selfdrive/ui/qt/onroad/onroad_home.h"

#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPushButton>
#include <QStackedLayout>

#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/qt/offroad/npilot_status.h"

// nPilotOS: the S20's screen corners are round and cut the border there, so the border is wider and its inner
// corners follow the screen's (radius by eye on the phone; Android reports none)
constexpr int kNpilotBorder = 26, kNpilotScreenRadius = 114;
// GC pilot (as g_blinker): a car in the left / right blind spot paints that side of the border yellow
static const QColor kBsdColor(255, 215, 0);
// GC pilot (TiphTech c3 halo.h): the top half of the border while slowing, blending into the colour below it
static const QColor kBrakeColor(255, 35, 30);

static QLinearGradient brakeGradient(const QRectF &r, const QColor &below) {
  QLinearGradient g(0, r.top(), 0, r.bottom());
  g.setColorAt(0.0, kBrakeColor);
  g.setColorAt(0.42, kBrakeColor);
  g.setColorAt(0.58, below);
  g.setColorAt(1.0, below);
  return g;
}

BorderCorners::BorderCorners(QWidget *parent, int border, int radius) : QWidget(parent), border(border), radius(radius) {
  setAttribute(Qt::WA_TransparentForMouseEvents, true);
}

void BorderCorners::paintEvent(QPaintEvent *event) {
  QPainter p(this);
  p.setRenderHint(QPainter::Antialiasing);
  QPainterPath ring, inner;
  ring.addRect(rect());
  const int r = std::max(radius - border, 0);
  inner.addRoundedRect(QRectF(rect()).adjusted(border, border, -border, -border), r, r);
  const QPainterPath band = ring.subtracted(inner);
  if (braking) p.fillPath(band, brakeGradient(rect(), color));
  else p.fillPath(band, color);
  // the blind spot sides: the side's border and its round inner corners
  const int side = border + r;
  if (left_bsd) {
    QPainterPath s;
    s.addRect(QRectF(0, 0, side, height()));
    p.fillPath(band.intersected(s), kBsdColor);
  }
  if (right_bsd) {
    QPainterPath s;
    s.addRect(QRectF(width() - side, 0, side, height()));
    p.fillPath(band.intersected(s), kBsdColor);
  }
}

OnroadWindow::OnroadWindow(QWidget *parent) : QWidget(parent) {
  if (isNpilotOS()) border = kNpilotBorder;
  QVBoxLayout *main_layout  = new QVBoxLayout(this);
  main_layout->setMargin(border);
  QStackedLayout *stacked_layout = new QStackedLayout;
  stacked_layout->setStackingMode(QStackedLayout::StackAll);
  main_layout->addLayout(stacked_layout);

  nvg = new AnnotatedCameraWidget(VISION_STREAM_ROAD, this);

  QWidget * split_wrapper = new QWidget;
  split = new QHBoxLayout(split_wrapper);
  split->setContentsMargins(0, 0, 0, 0);
  split->setSpacing(0);
  split->addWidget(nvg);

  if (getenv("DUAL_CAMERA_VIEW")) {
    CameraWidget *arCam = new CameraWidget("camerad", VISION_STREAM_ROAD, this);
    split->insertWidget(0, arCam);
  }

  stacked_layout->addWidget(split_wrapper);

  alerts = new OnroadAlerts(this);
  alerts->setAttribute(Qt::WA_TransparentForMouseEvents, true);
  stacked_layout->addWidget(alerts);

  // setup stacking order
  alerts->raise();

  end_test = new QPushButton(tr("End Test"), this);
  end_test->setStyleSheet(R"(
    QPushButton { font-size: 40px; font-weight: 600; padding: 22px 40px; border-radius: 26px; color: #f4c21b;
                  background-color: rgba(16, 18, 21, 168); border: 2px solid rgba(244, 194, 27, 115); }
    QPushButton:pressed { background-color: rgba(16, 18, 21, 230); }
  )");
  end_test->adjustSize();
  end_test->hide();
  QObject::connect(end_test, &QPushButton::clicked, [=]() { Params().putBool("NpilotOnroadTest", false); });

  // the onroad test's camera view: without a car the speed never picks the ultra-wide, so a button does
  test_cam = new QPushButton(this);
  test_cam->setStyleSheet(R"(
    QPushButton { font-size: 40px; font-weight: 600; padding: 22px 40px; border-radius: 26px; color: #eef1f4;
                  background-color: rgba(16, 18, 21, 168); border: 2px solid rgba(255, 255, 255, 20); }
    QPushButton:pressed { background-color: rgba(16, 18, 21, 230); }
  )");
  test_cam->hide();
  setTestWideCam(false);
  QObject::connect(test_cam, &QPushButton::clicked, [=]() {
    if (nvg->hasWideCam()) setTestWideCam(!nvg->test_wide_cam);
  });

  record_dropped = new QLabel(tr("Drive video dropped frames"), this);
  record_dropped->setStyleSheet("font-size: 40px; font-weight: 500; padding: 20px 40px; border-radius: 10px; "
                                "color: #FFFFFF; background-color: rgba(226, 44, 44, 200);");
  record_dropped->adjustSize();
  record_dropped->setAttribute(Qt::WA_TransparentForMouseEvents, true);
  record_dropped->hide();

  if (isNpilotOS()) {
    corners = new BorderCorners(this, border, kNpilotScreenRadius);
    corners->color = bg;
    recorder = new ScreenRecoder(this);
  }

  setAttribute(Qt::WA_OpaquePaintEvent);
  QObject::connect(uiState(), &UIState::uiUpdate, this, &OnroadWindow::updateState);
  QObject::connect(uiState(), &UIState::offroadTransition, this, &OnroadWindow::offroadTransition);
}

void OnroadWindow::setTestWideCam(bool wide) {
  nvg->test_wide_cam = wide;
  test_cam->setText(wide ? tr("Camera: Wide") : tr("Camera: Main"));
  test_cam->adjustSize();
  test_cam->move(end_test->x() - 20 - test_cam->width(), end_test->y());
}

void OnroadWindow::updateState(const UIState &s) {
  if (!s.scene.started) {
    return;
  }

  // The button's own state, not isVisible(): that is false while settings cover
  // the driving screen, which would let the test's alerts in.
  const bool onroad_test = !end_test->isHidden();
  // a real (panda) ignition ends the onroad test (hardwared)
  if (s.scene.ignition && onroad_test) {
    end_test->hide();
    test_cam->hide();
    setTestWideCam(false);
  }
  // the onroad test has no car or panda: its alerts (CAN error, ...) stay hidden but the
  // phone battery warning (offroadTransition cleared them when the test started)
  alerts->updateState(s, !end_test->isHidden());
  nvg->updateState(s);

  if (isNpilotOS() && s.sm->frame % UI_FREQ == 0) {
    const bool dropped = !Params().get("Offroad_NpilotRecordDropped").empty();
    if (dropped == record_dropped->isHidden()) {
      record_dropped->setVisible(dropped);
      record_dropped->raise();
    }
  }

  if (s.sm->frame % UI_FREQ == 0) {
    const std::string v = Params().get("S20GlbOnroad");
    const bool glb = v.empty() || std::atoi(v.c_str()) != 0;
    if (glb != glb_onroad) {
      glb_onroad = glb;
      layoutButtons();
    }
  }
  alerts->setGlbStyle(glb_onroad);

  // GC pilot (as g_blinker): blind spot side bars, repainted when they change
  const auto car_state = (*s.sm)["carState"].getCarState();
  const bool left = car_state.getLeftBlindspot(), right = car_state.getRightBlindspot();
  const bool bsd_changed = left != left_bsd || right != right_bsd;
  left_bsd = left;
  right_bsd = right;

  const bool brake_now = updateBraking(s);
  const bool brake_changed = brake_now != braking;
  braking = brake_now;

  QColor bgColor = glb_onroad ? glbBorderColor(s) : bg_colors[s.status];
  if (bg != bgColor || bsd_changed || brake_changed) {
    // repaint border
    bg = bgColor;
    update();
    if (corners) {
      corners->color = bg;
      corners->left_bsd = left_bsd;
      corners->right_bsd = right_bsd;
      corners->braking = braking;
      corners->update();
    }
  }
}

bool OnroadWindow::updateBraking(const UIState &s) {
  const SubMaster &sm = *s.sm;
  if (!s.scene.started || !sm.alive("carState")) {
    decel_active = cruise_braking = false;
    decel_since = 0;
    return false;
  }
  const auto cs = sm["carState"].getCarState();
  const uint64_t now = millis_since_boot();
  const float a_ego = cs.getAEgo();
  if (!std::isfinite(a_ego)) {
    decel_active = false;
    decel_since = 0;
  } else {
    const bool requested = -a_ego >= (decel_active ? 0.4f : 0.6f);
    if (requested == decel_active) {
      decel_since = 0;
    } else if (decel_since == 0 || now < decel_since) {
      decel_since = now;
    } else if (now - decel_since >= (decel_active ? 400U : 150U)) {
      decel_active = requested;
      decel_since = 0;
    }
  }
  float cruise_accel = 0.0f;
  if (sm.alive("longitudinalPlan")) {
    const auto accels = sm["longitudinalPlan"].getLongitudinalPlan().getAccels();
    if (accels.size() > 0) cruise_accel = accels[0];
  }
  cruise_braking = cs.getCruiseState().getEnabled() && std::isfinite(cruise_accel) &&
                   -cruise_accel >= (cruise_braking ? 0.03f : 0.1f);
  return cs.getBrakePressed() || cruise_braking || decel_active;
}

void OnroadWindow::offroadTransition(bool offroad) {
  alerts->clear();
  end_test->setVisible(!offroad && isNpilotOS() && Params().getBool("NpilotOnroadTest"));
  end_test->raise();
  setTestWideCam(false);  // each test (and each drive) starts on the main camera
  test_cam->setVisible(!end_test->isHidden());
  test_cam->raise();
}

// g_blinker's border: grey disengaged, sky blue engaged / overriding, orange for a prompt, red for a critical alert
QColor OnroadWindow::glbBorderColor(const UIState &s) const {
  const auto ss = (*s.sm)["selfdriveState"].getSelfdriveState();
  if (s.scene.started && s.sm->rcv_frame("selfdriveState") >= s.scene.started_frame) {
    if (ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::USER_PROMPT) return QColor(0xDA, 0x6F, 0x25, 0xf1);
    if (ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::CRITICAL) return QColor(0xC9, 0x22, 0x31, 0xf1);
  }
  return s.status == STATUS_DISENGAGED ? QColor(0x80, 0x80, 0x80, 0xe6) : QColor(0x87, 0xce, 0xeb, 0x66);
}

void OnroadWindow::resizeEvent(QResizeEvent *event) {
  QWidget::resizeEvent(event);
  if (corners) {
    corners->setGeometry(rect());
    corners->raise();
    alerts->raise();
  }
  layoutButtons();
}

// GC pilot: on g_blinker's screen a tap on the car between the tyre pressures (left panel, glb_hud.cc drawMainHud)
// starts / stops the screen recording; any other tap goes on to the home window (the sidebar)
void OnroadWindow::mousePressEvent(QMouseEvent *e) {
  if (recorder && glb_onroad) {
    const QPoint pt = nvg->mapFrom(this, e->pos());
    if (GlbHudRenderer::recordButtonRect().contains(pt)) {
      recorder->toggle();
      e->accept();
      return;
    }
  }
  QWidget::mousePressEvent(e);
}

// GC pilot: Qt sends the second tap of a double tap here and QWidget's default passes it to mousePressEvent, which
// would stop the recording it just started: a double tap on the car is one tap
void OnroadWindow::mouseDoubleClickEvent(QMouseEvent *e) {
  if (recorder && glb_onroad && GlbHudRenderer::recordButtonRect().contains(nvg->mapFrom(this, e->pos()))) {
    e->accept();
    return;
  }
  QWidget::mouseDoubleClickEvent(e);
}

void OnroadWindow::layoutButtons() {
  int end_test_right = width() - border - 40;
  if (recorder) {
    // g_blinker's screen: no button, a tap on the car between the tyre pressures records (mousePressEvent)
    recorder->setVisible(!glb_onroad);
    if (!glb_onroad) {
      // mirrors the left bottom icons: their centers are in the camera view (inside the border)
      const int cx = width() - border - UI_BORDER_SIZE * 2 - 192 / 2;
      const int cy = height() - border - UI_FOOTER_HEIGHT / 2 - 10;
      recorder->move(cx - recorder->width() / 2, cy - recorder->height() / 2);
      end_test_right = recorder->x() - 40;
    }
    recorder->raise();
  }
  end_test->move(end_test_right - end_test->width(), height() - end_test->height() - border - 40);
  test_cam->move(end_test->x() - 20 - test_cam->width(), end_test->y());
  record_dropped->move(border + 40, border + 40);
  end_test->raise();
  test_cam->raise();
  record_dropped->raise();
}

void OnroadWindow::paintEvent(QPaintEvent *event) {
  QPainter p(this);
  const QColor base(bg.red(), bg.green(), bg.blue(), 255);
  if (braking) p.fillRect(rect(), brakeGradient(rect(), base));
  else p.fillRect(rect(), base);
  if (left_bsd) {
    p.fillRect(QRect(0, 0, border, height()), kBsdColor);
  }
  if (right_bsd) {
    p.fillRect(QRect(width() - border, 0, border, height()), kBsdColor);
  }
}
