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
// GC pilot: the status colour is soft: full at the bottom, faint toward the top. A warning's orange or red is full all around
static QBrush statusBrush(const QColor &color, int height) {
  if (isWarningColor(color)) return QColor(color.red(), color.green(), color.blue());
  QLinearGradient g(0, 0, 0, height);
  for (int i = 0; i <= 20; ++i) {
    const float k = statusStrength(i / 20.0f);
    g.setColorAt(i / 20.0, QColor(color.red() * k, color.green() * k, color.blue() * k));
  }
  return g;
}

// GC pilot (as g_blinker): a car in the left / right blind spot paints that side of the border yellow, in the same way
static QBrush bsdBrush(int height) {
  QLinearGradient g(0, 0, 0, height);
  for (int i = 0; i <= 20; ++i) g.setColorAt(i / 20.0, blindSpotColor(i / 20.0f));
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
  p.fillPath(band, statusBrush(color, height()));
  // the blind spot sides: the side's border and its round inner corners
  const int side = border + r;
  if (left_bsd) {
    QPainterPath s;
    s.addRect(QRectF(0, 0, side, height()));
    p.fillPath(band.intersected(s), bsdBrush(height()));
  }
  if (right_bsd) {
    QPainterPath s;
    s.addRect(QRectF(width() - side, 0, side, height()));
    p.fillPath(band.intersected(s), bsdBrush(height()));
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

  const bool big_model = s.sm->alive("modelV2") && (*s.sm)["modelV2"].getModelV2().getBig();
  QColor bgColor = glb_onroad ? glbBorderColor(s) : s.status == STATUS_ENGAGED && big_model ? bg_color_big_model : bg_colors[s.status];
  if (bg != bgColor || bsd_changed) {
    // repaint border
    bg = bgColor;
    nvg->status_color = bg;
    update();
    if (corners) {
      corners->color = bg;
      corners->left_bsd = left_bsd;
      corners->right_bsd = right_bsd;
      corners->update();
    }
  }
}

void OnroadWindow::offroadTransition(bool offroad) {
  alerts->clear();
  end_test->setVisible(!offroad && isNpilotOS() && Params().getBool("NpilotOnroadTest"));
  end_test->raise();
  setTestWideCam(false);  // each test (and each drive) starts on the main camera
  test_cam->setVisible(!end_test->isHidden());
  test_cam->raise();
}

// g_blinker's border: grey disengaged, sky blue engaged / overriding, orange for a prompt, red for a critical alert;
// purple engaged on the external model, as the phone ROM
QColor OnroadWindow::glbBorderColor(const UIState &s) const {
  QColor c = GlbHudRenderer::statusColor(s);
  const auto ss = (*s.sm)["selfdriveState"].getSelfdriveState();
  const bool alert = s.scene.started && s.sm->rcv_frame("selfdriveState") >= s.scene.started_frame &&
                     (ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::USER_PROMPT ||
                      ss.getAlertStatus() == cereal::SelfdriveState::AlertStatus::CRITICAL);
  if (!alert && s.status == STATUS_ENGAGED && s.sm->alive("modelV2") && (*s.sm)["modelV2"].getModelV2().getBig()) return bg_color_big_model;
  c.setAlpha(alert ? 0xf1 : s.status == STATUS_DISENGAGED ? 0xe6 : 0x66);
  return c;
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
// starts / stops the screen recording, a tap on the driving personality button steps it; any other tap goes on to the
// home window (the sidebar)
void OnroadWindow::mousePressEvent(QMouseEvent *e) {
  if (glb_onroad) {
    const QPoint pt = nvg->mapFrom(this, e->pos());
    if (recorder && GlbHudRenderer::recordButtonRect().contains(pt)) {
      recorder->toggle();
      e->accept();
      return;
    }
    if (GlbHudRenderer::parallaxButtonRect().contains(pt)) {
      GlbHudRenderer::toggleParallax();
      e->accept();
      return;
    }
    if (GlbHudRenderer::personalityButtonRect().contains(pt)) {
      GlbHudRenderer::cyclePersonality();
      e->accept();
      return;
    }
  }
  QWidget::mousePressEvent(e);
}

// GC pilot: Qt sends the second tap of a double tap here and QWidget's default passes it to mousePressEvent, which
// would stop the recording it just started: a double tap on the car or on the Parallax button is one tap
void OnroadWindow::mouseDoubleClickEvent(QMouseEvent *e) {
  const QPoint dpt = nvg->mapFrom(this, e->pos());
  if (glb_onroad && ((recorder && GlbHudRenderer::recordButtonRect().contains(dpt)) || GlbHudRenderer::parallaxButtonRect().contains(dpt))) {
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
  p.fillRect(rect(), statusBrush(bg, height()));
  if (left_bsd) {
    p.fillRect(QRect(0, 0, border, height()), bsdBrush(height()));
  }
  if (right_bsd) {
    p.fillRect(QRect(width() - border, 0, border, height()), bsdBrush(height()));
  }
}
