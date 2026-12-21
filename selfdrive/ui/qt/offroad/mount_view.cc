#include "selfdrive/ui/qt/offroad/mount_view.h"

#include <algorithm>
#include <cmath>

#include <QFontMetricsF>
#include <QPainter>

#include "selfdrive/ui/qt/offroad/mount_math.h"
#include "selfdrive/ui/qt/util.h"

float npilotFocalLength();  // annotated_camera.cc: the main camera's focal length at 1920 px width

namespace {
const QColor LIME(60, 220, 90), YELLOW(255, 214, 0), BAD(201, 34, 49), WARN(218, 202, 37), GREY(160, 160, 160);
}

MountViewWindow::MountViewWindow(QWidget *parent) : CameraWidget("camerad", VISION_STREAM_ROAD, parent) {
  QObject::connect(this, &CameraWidget::clicked, this, &MountViewWindow::done);
  QObject::connect(&timer, &QTimer::timeout, this, &MountViewWindow::readSensor);
}

void MountViewWindow::showEvent(QShowEvent *event) {
  params.putBool("S20MountView", true);
  ctx.reset(Context::create());
  accel.reset(SubSocket::create(ctx.get(), "accelerometer", "127.0.0.1", true));  // conflated: the newest only
  have_g = false;
  shown.start();
  timer.start(50);
  device()->resetInteractiveTimeout(60);
  CameraWidget::showEvent(event);
}

void MountViewWindow::hideEvent(QHideEvent *event) {
  params.putBool("S20MountView", false);
  timer.stop();
  accel.reset();
  ctx.reset();
  stopVipcThread();
  CameraWidget::hideEvent(event);
}

void MountViewWindow::readSensor() {
  if (accel) {
    std::unique_ptr<Message> msg(accel->receive(true));
    if (msg) {
      capnp::FlatArrayMessageReader cmsg(aligned.align(msg.get()));
      auto v = cmsg.getRoot<cereal::Event>().getAccelerometer().getAcceleration().getV();
      if (v.size() == 3) {
        // a little smoothing (~0.15 s) against hand shake; the first reading as it is
        const double a = have_g ? 0.3 : 1.0;
        for (int i = 0; i < 3; i++) g[i] += a * (v[i] - g[i]);
        have_g = true;
        last_g.start();
      }
    }
  }
  device()->resetInteractiveTimeout(60);  // the screen stays on while it is open
  // gravity is the tilt only standing still: close when the car moves off (~10 km/h)
  const UIState &s = *uiState();
  if (s.scene.started && (*s.sm)["carState"].getCarState().getVEgo() > 2.8) emit done();
  update();
}

mat4 MountViewWindow::calcFrameMatrix() {
  // the frame filling the view around its centre, no calibration: the guide is drawn in frame pixels
  const float sw = stream_width > 0 ? stream_width : 1920, sh = stream_height > 0 ? stream_height : 1440;
  const float zoom = std::max(width() / sw, height() / sh);
  return mat4{{
    zoom * sw / width(), 0.0, 0.0, 0.0,
    0.0, zoom * sh / height(), 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
  }};
}

void MountViewWindow::paintGL() {
  CameraWidget::paintGL();
  bool starting;
  {
    std::lock_guard lk(frame_lock);
    starting = frames.empty();
  }
  QPainter p(this);
  p.setRenderHint(QPainter::Antialiasing);
  p.setRenderHint(QPainter::TextAntialiasing);
  if (starting) {
    p.setPen(Qt::white);
    p.setFont(InterFont(60, QFont::Bold));
    p.drawText(QRect(0, height() / 2, width(), height() / 2), Qt::AlignHCenter | Qt::AlignTop, tr("camera starting"));
  }
  drawGuide(p);
}

void MountViewWindow::drawGuide(QPainter &p) {
  using namespace mount_math;
  const int W = width(), H = height();
  const float k = H / 1080.f;
  const double sw = stream_width > 0 ? stream_width : 1920, sh = stream_height > 0 ? stream_height : 1440;
  const double zoom = std::max(W / sw, H / sh);
  const double f = npilotFocalLength() * sw / 1920, cx = sw / 2, cy = sh / 2;
  auto X = [&](double fx) { return W / 2.0 + (fx - cx) * zoom; };
  auto Y = [&](double fy) { return H / 2.0 + (fy - cy) * zoom; };

  auto pen = [&](const QColor &c, float w, bool dashed) {
    QPen pn(c, w);
    if (dashed) pn.setDashPattern({24 / w * k, 16 / w * k});
    return pn;
  };
  auto label = [&](const QString &s, double y, const QColor &c) {
    p.setFont(InterFont(30 * k, QFont::Bold));
    const QRectF r(0, y < 60 * k ? y + 8 * k : y - 48 * k, W - 30 * k, 40 * k);
    p.setPen(QColor(0, 0, 0, 200));
    for (int dx : {-2, 2}) for (int dy : {-2, 2}) p.drawText(r.translated(dx, dy), Qt::AlignRight | Qt::AlignVCenter, s);
    p.setPen(c);
    p.drawText(r, Qt::AlignRight | Qt::AlignVCenter, s);
  };
  // a full-width line at frame row fy; one outside the picture at its edge, with an arrow
  auto hline = [&](double fy, const QColor &c, float w, const QString &s) {
    const double y = Y(fy);
    const QString arrow = y < 0 ? tr(" ▲ above the screen") : y > H ? tr(" ▼ below the screen") : "";
    const double yy = std::clamp(y, 3.0 * k, H - 3.0 * k);
    p.setPen(pen(c, w * k, true));
    p.drawLine(QPointF(0, yy), QPointF(W, yy));
    label(s + arrow, yy, c);
  };

  // straight ahead (yaw limits: the far road end has to be between the yellow lines; gravity cannot tell left / right)
  p.setPen(pen(QColor(255, 255, 255, 140), 2 * k, false));
  p.drawLine(QPointF(X(cx), 0), QPointF(X(cx), H));
  p.setPen(pen(YELLOW, 4 * k, true));
  for (double yaw : {YAW_MAX, -YAW_MAX}) p.drawLine(QPointF(X(aheadXAtYaw(yaw, f, cx)), 0), QPointF(X(aheadXAtYaw(yaw, f, cx)), H));
  // where the horizon is at the pitch limits and at their middle
  hline(horizonYAtPitch(PITCH_DOWN_MAX, f, cy), BAD, 4, tr("Phone down %1° (limit)").arg(PITCH_DOWN_MAX, 0, 'f', 1));
  hline(horizonYAtPitch(-PITCH_UP_MAX, f, cy), BAD, 4, tr("Phone up %1° (limit)").arg(PITCH_UP_MAX, 0, 'f', 1));
  hline(horizonYAtPitch(PITCH_MID, f, cy), QColor(255, 255, 255, 200), 3, tr("Middle (down %1°)").arg(PITCH_MID, 0, 'f', 1));

  // the horizon from the accelerometer: green inside openpilot's pitch range, red outside
  double u[3];
  const bool fresh = have_g && last_g.elapsed() < 1000;
  const bool level = fresh && upInCamera(g[0], g[1], g[2], u) && std::abs(u[1]) > 0.1;
  double pt = 0, rl = 0;
  if (level) {
    pt = pitch(u);
    rl = roll(u);
    const double fx0 = cx - W / 2.0 / zoom, fx1 = cx + W / 2.0 / zoom;
    const QPointF a(0, Y(horizonY(u, fx0, f, cx, cy))), b(W, Y(horizonY(u, fx1, f, cx, cy)));
    p.setPen(pen(QColor(0, 0, 0, 160), 12 * k, false));
    p.drawLine(a, b);
    p.setPen(pen(pitchOk(pt) ? LIME : BAD, 6 * k, false));
    p.drawLine(a, b);
  }

  // the numbers, top left (left of the left yellow line)
  const float x0 = 30 * k, y0 = 30 * k, lh = 50 * k;
  const float pw = std::min<float>(X(aheadXAtYaw(-YAW_MAX, f, cx)) - x0 - 30 * k, 880 * k);
  p.setPen(Qt::NoPen);
  p.setBrush(QColor(0, 0, 0, 190));
  p.drawRoundedRect(QRectF(x0, y0, pw, 6 * lh + 30 * k), 24 * k, 24 * k);
  p.setBrush(Qt::NoBrush);
  const float tx = x0 + 28 * k, maxw = pw - 56 * k;
  float ty = y0 + 55 * k;
  auto text = [&](const QString &s, const QColor &c, float size) {
    QFont font = InterFont(size * k);
    const float tw = QFontMetricsF(font).horizontalAdvance(s);
    if (tw > maxw) font.setStretch(std::max(50, int(100 * maxw / tw)));  // squeezed to fit the panel
    p.setFont(font);
    p.setPen(c);
    p.drawText(QPointF(tx, ty), s);
    ty += lh;
  };
  text(tr("Mount angle (phone sensor)"), Qt::white, 40);
  if (level) {
    const QString pitch_s = pt >= 0 ? tr("Up / down   pointed down %1°").arg(pt, 0, 'f', 1)
                                    : tr("Up / down   pointed up %1°").arg(-pt, 0, 'f', 1);
    text(pitchOk(pt) ? pitch_s : pitch_s + tr("  out of range"), pitchOk(pt) ? LIME : BAD, 34);
    text(std::abs(rl) < 0.05 ? tr("Side tilt   level")
         : rl > 0 ? tr("Side tilt   right side %1° lower").arg(rl, 0, 'f', 1)
                  : tr("Side tilt   left side %1° lower").arg(-rl, 0, 'f', 1),
         std::abs(rl) <= 1.0 ? LIME : WARN, 34);
  } else if (!fresh && shown.elapsed() > 8000) {
    text(tr("No accelerometer reading"), BAD, 34);
    ty += lh;
  } else {
    text(fresh ? tr("Reading the sensor... (not with the phone lying flat)") : tr("Reading the sensor..."), WARN, 34);
    ty += lh;
  }
  text(tr("Left / right   the far road end between the yellow lines"), YELLOW, 34);
  text(tr("Allowed: up %1° to down %2°, left / right within %3°")
           .arg(PITCH_UP_MAX, 0, 'f', 1).arg(PITCH_DOWN_MAX, 0, 'f', 1).arg(YAW_MAX, 0, 'f', 1), GREY, 28);
  text(tr("Park on level ground · green line near the white dashes · tap: close"), GREY, 28);
}
