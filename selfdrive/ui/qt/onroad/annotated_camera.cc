
#include "selfdrive/ui/qt/onroad/annotated_camera.h"

#include <QPainter>
#include <algorithm>
#include <cmath>

#include "common/swaglog.h"
#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/qt/onroad/buttons.h"
#include "selfdrive/ui/qt/offroad/npilot_status.h"

#include <QFile>
#include <QDir>
#include <QJsonDocument>
#include <QJsonObject>

// an S20 FE, by the camera sensors the kernel lists (common/transformations/camera.py is_npilot_fe)
static bool isNpilotFe() {
  static const bool fe = []() {
    const QDir dir("/sys/class/camera/rear");
    for (const QString &name : dir.entryList({"*camtype"}, QDir::Files | QDir::System)) {
      QFile f(dir.filePath(name));
      if (f.open(QIODevice::ReadOnly) && f.readAll().contains("3L6")) return true;
    }
    return false;
  }();
  return fe;
}

// nPilotOS (Galaxy S20): the main camera's focal length in pixels at 1920 width, written by
// system/npilot/camerad.py (the bridge's value x4/3, x1 on the FE); the same file and fallback as
// common/transformations/camera.py.
float npilotFocalLength() {
  static const float focal = []() {
    const float scale = isNpilotFe() ? 1.0f : 4.0f / 3;  // camera.py npilot_road_focal_scale
    QFile f("/data/npilot_camera.json");
    const QJsonObject data = f.open(QIODevice::ReadOnly) ? QJsonDocument::fromJson(f.readAll()).object() : QJsonObject();
    const float v = data.value("road_focal_length").toDouble();
    if (v <= 0) return 3000.0f * 1920 / 4032 * scale;
    return data.contains("road_focal_scale") ? v : v * scale / (4.0f / 3);  // written before the FE had its own scale
  }();
  return focal;
}

// nPilotOS ultra-wide (the wide road stream), its own optics against the main camera (1904.76 px): a pinhole of
// 769.3 px at (961.3, 722.3), turned from the main camera by pitch -0.21 deg and roll +0.23 deg. Fitted on
// 2026-11-08 by matching the edges of main and ultra-wide frames of the same frame id (32 pairs, day and night,
// SM-G986N); lens distortion did not improve the fit. The 2026-10-27 values (780 px at (979, 712), no turn) drew the
// right lane line 17-32 px right of the road's line. Not camera.py's _NPILOT_WIDE: that one imitates the comma wide
// camera for the model.
// a comma 3's road camera on its screen: focal length 2648 px at zoom 1.1 (FCAM_INTRINSIC_MATRIX, the zoom below)
static const float COMMA_ROAD_SCREEN_F = 2648.0f * 1.1f;
struct NpilotWide {
  float f, cx, cy, roll, pitch, yaw;  // px at 1920x1440; degrees from the main camera
};
static const NpilotWide NPILOT_S20_WIDE = {769.3f, 961.3f, 722.3f, 0.23f, -0.21f, 0.01f};
// the S20 FE's (S5K3L6) against its main camera of 1428.6 px, measured 2026-12-25 on SM-G781N: camera.py _NPILOT_FE_WIDE
static const NpilotWide NPILOT_FE_WIDE = {754.4f, 956.7f, 736.0f, 0.24f, 0.0f, 0.0f};
static const NpilotWide &npilotWide() { return isNpilotFe() ? NPILOT_FE_WIDE : NPILOT_S20_WIDE; }

// Pixel in the ultra-wide frame (scaled by sx, sy from 1920x1440) of a main camera view direction (z > 0).
static Eigen::Vector2f npilotWidePixel(const Eigen::Vector3f &main_view, float sx, float sy) {
  static const NpilotWide &w = npilotWide();
  static const Eigen::Matrix3f wide_from_main = (
      Eigen::AngleAxisf(w.roll * M_PI / 180.0f, Eigen::Vector3f::UnitZ()) *   // (view frame z forward)
      Eigen::AngleAxisf(w.pitch * M_PI / 180.0f, Eigen::Vector3f::UnitX()) *  // (x right)
      Eigen::AngleAxisf(w.yaw * M_PI / 180.0f, Eigen::Vector3f::UnitY())      // (y down)
    ).toRotationMatrix();
  const Eigen::Vector3f d = wide_from_main * main_view;
  return {(w.cx + w.f * d.x() / d.z()) * sx, (w.cy + w.f * d.y() / d.z()) * sy};
}

// Window that shows camera view and variety of info drawn on top
AnnotatedCameraWidget::AnnotatedCameraWidget(VisionStreamType type, QWidget *parent)
    : fps_filter(UI_FREQ, 3, 1. / UI_FREQ), CameraWidget("camerad", type, parent) {
  pm = std::make_unique<PubMaster>(std::vector<const char*>{"uiDebug"});

  main_layout = new QVBoxLayout(this);
  main_layout->setMargin(UI_BORDER_SIZE);
  main_layout->setSpacing(0);
}

void AnnotatedCameraWidget::updateState(const UIState &s) {
  dmon.updateState(s);
  if (s.sm->frame % UI_FREQ == 0) {
    const std::string v = Params().get("S20GlbOnroad");
    glb_onroad = v.empty() || std::atoi(v.c_str()) != 0;
  }
}

void AnnotatedCameraWidget::initializeGL() {
  CameraWidget::initializeGL();
  qInfo() << "OpenGL version:" << QString((const char*)glGetString(GL_VERSION));
  qInfo() << "OpenGL vendor:" << QString((const char*)glGetString(GL_VENDOR));
  qInfo() << "OpenGL renderer:" << QString((const char*)glGetString(GL_RENDERER));
  qInfo() << "OpenGL language version:" << QString((const char*)glGetString(GL_SHADING_LANGUAGE_VERSION));

  prev_draw_t = millis_since_boot();
  setBackgroundColor(bg_colors[STATUS_DISENGAGED]);
}

mat4 AnnotatedCameraWidget::calcFrameMatrix() {
  // Project point at "infinity" to compute x and y offsets
  // to ensure this ends up in the middle of the screen
  // for narrow come and a little lower for wide cam.
  // TODO: use proper perspective transform?

  // Select intrinsic matrix and calibration based on camera type
  auto *s = uiState();
  bool wide_cam = active_stream_type == VISION_STREAM_WIDE_ROAD;
  Eigen::Matrix3f intrinsic_matrix = wide_cam ? ECAM_INTRINSIC_MATRIX : FCAM_INTRINSIC_MATRIX;
  const auto &calibration = wide_cam ? s->scene.view_from_wide_calib : s->scene.view_from_calib;
  float zoom = wide_cam ? 2.0 : 1.1;

  int w = width(), h = height();
  const bool npilot = isNpilotOS() && stream_width > 0 && stream_height > 0;
  const bool npilot_wide = npilot && wide_cam;
  const float sx = stream_width / 1920.0f, sy = stream_height / 1440.0f;
  if (npilot) {
    // The S20 frames (1920x1440, 4:3) are not the comma ones these constants
    // describe; the zoom below fills the view.
    if (npilot_wide) {
      // Placement only (principal point); points use npilotWidePixel.
      intrinsic_matrix << npilotWide().f * sx, 0.0, npilotWide().cx * sx,
                          0.0, npilotWide().f * sx, npilotWide().cy * sy,
                          0.0, 0.0, 1.0;
    } else {
      // main camera: common/transformations/camera.py
      const float f = npilotFocalLength() * sx;
      intrinsic_matrix << f, 0.0, stream_width / 2.0f,
                          0.0, f, stream_height / 2.0f,
                          0.0, 0.0, 1.0;
    }
  }

   // Compute the calibration transformation matrix
  const auto calib_transform = intrinsic_matrix * calibration;
  Eigen::Vector3f inf(1000., 0., 0.);
  auto Kep = calib_transform * inf;
  Eigen::Vector2f horizon(Kep.x() / Kep.z(), Kep.y() / Kep.z());
  if (npilot_wide) horizon = npilotWidePixel(s->scene.view_from_calib * inf, sx, sy);

  float center_x = intrinsic_matrix(0, 2);
  float center_y = intrinsic_matrix(1, 2);
  // The frame around the principal point; on comma cameras it is the frame center,
  // on the S20 ultra-wide it is not. Room on the shorter side of each axis:
  const float frame_w = stream_width > 0 ? stream_width : 2 * center_x;
  const float frame_h = stream_height > 0 ? stream_height : 2 * center_y;
  const float half_x = std::min(center_x, frame_w - center_x);
  const float half_y = std::min(center_y, frame_h - center_y);
  if (isNpilotOS() && stream_width > 0 && stream_height > 0) {
    zoom = std::max(w / 2.f / half_x, h / 2.f / half_y);  // fill the view
    if (!npilot_wide) {
      // main camera: as much of the road as a comma 3 shows (its road camera at zoom 1.1), not just a filled view:
      // 1.53 instead of 1.25, 10.5 deg below the horizon instead of 12.8 (less of the bonnet; on request)
      zoom = std::max(zoom, COMMA_ROAD_SCREEN_F / intrinsic_matrix(0, 0));
    }
  }

  // never negative: a frame that just fits (nPilotOS fills the width) has no room to move
  float max_x_offset = std::max(0.f, half_x * zoom - w / 2 - 5);
  float max_y_offset = std::max(0.f, half_y * zoom - h / 2 - 5);
  float x_offset = std::clamp<float>((horizon.x() - center_x) * zoom, -max_x_offset, max_x_offset);
  float y_offset = std::clamp<float>((horizon.y() - center_y) * zoom, -max_y_offset, max_y_offset);

  // Apply transformation such that video pixel coordinates match video
  // 1) Put (0, 0) in the middle of the video
  // 2) Apply same scaling as video
  // 3) Put (0, 0) in top left corner of video
  Eigen::Matrix3f video_transform =(Eigen::Matrix3f() <<
    zoom, 0.0f, (w / 2 - x_offset) - (center_x * zoom),
    0.0f, zoom, (h / 2 - y_offset) - (center_y * zoom),
    0.0f, 0.0f, 1.0f).finished();

  if (npilot) {
    // project each point: model outputs are seen from npilot_road_shift (modeld's camera shift), so lane lines, road
    // edges and vision leads move back to the main camera; the path (it starts at the car, not at the shifted view) and
    // radar leads (the car's own frame) stay; the ultra-wide then turns from the main camera (npilotWidePixel)
    const Eigen::Matrix3f view_from_calib = s->scene.view_from_calib;
    const Eigen::Vector3f view_shift = VIEW_FROM_DEVICE * s->scene.npilot_road_shift;
    const Eigen::Matrix3f K = intrinsic_matrix;
    view_to_screen = [=](const Eigen::Vector3f &v, bool, QPointF *out) {
      if (v.z() <= 0) return false;  // behind the camera
      Eigen::Vector2f px;
      if (npilot_wide) {
        px = npilotWidePixel(v, sx, sy);
      } else {
        const Eigen::Vector3f k = K * v;
        px = {k.x() / k.z(), k.y() / k.z()};
      }
      const Eigen::Vector3f sc = video_transform * Eigen::Vector3f(px.x(), px.y(), 1.f);
      *out = QPointF(sc.x(), sc.y());
      return true;
    };
    model.setProjection([=, to_screen = view_to_screen](const Eigen::Vector3f &p, bool shifted, QPointF *out) {
      return to_screen(view_from_calib * p + (shifted ? view_shift : Eigen::Vector3f::Zero()), false, out);
    });
  } else {
    model.setTransform(video_transform * calib_transform);
  }

  // The quad spans the frame and is centered on the frame center.
  float zx = zoom * frame_w / w;
  float zy = zoom * frame_h / h;
  float tx = (-x_offset + (frame_w / 2 - center_x) * zoom) / w * 2;
  float ty = (y_offset - (frame_h / 2 - center_y) * zoom) / h * 2;
  return mat4{{
    zx, 0.0, 0.0, tx,
    0.0, zy, 0.0, ty,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
  }};
}

void AnnotatedCameraWidget::paintGL() {
}

static float smooth(float t) { t = std::clamp(t, 0.0f, 1.0f); return t * t * (3 - 2 * t); }

float statusStrength(float at) { return 0.14f + 0.86f * smooth((at - 0.1f) / 0.9f); }

bool isWarningColor(const QColor &color) { return color.red() > 0xb0 && color.blue() < 0x60; }

// GC pilot: the border's status colour goes on a little into the picture from the bottom, and hardly from the top
void AnnotatedCameraWidget::drawStatusGlow(QPainter &p) {
  auto glow = [&](int from, int to, float strength) {
    QLinearGradient g(0, from, 0, to);
    for (int i = 0; i <= 8; ++i) {
      const float left = 1 - i / 8.0f;
      g.setColorAt(i / 8.0, QColor(status_color.red(), status_color.green(), status_color.blue(), (int)(255 * strength * left * left)));
    }
    p.fillRect(QRect(0, std::min(from, to), width(), std::abs(to - from)), g);
  };
  const bool warning = isWarningColor(status_color);
  glow(height(), height() - 110, warning ? 0.6f : 0.42f);
  glow(0, 70, warning ? 0.6f : 0.10f);
}

QColor blindSpotColor(float at) {
  return QColor(247, 203, 70, (int)(255 * smooth((at - 0.05f) / 0.9f)));
}

// GC pilot: a car in the blind spot: a soft yellow light from that side's edge into the picture, strongest at the
// bottom and gone toward the top; it comes and goes over some frames. The border there (onroad_home.cc) goes with it
void AnnotatedCameraWidget::drawBlindSpots(QPainter &p) {
  static const QImage glow = [] {  // from the left edge inward, stretched over the side
    constexpr int W = 64, H = 64;
    QImage image(W, H, QImage::Format_ARGB32_Premultiplied);
    for (int y = 0; y < H; ++y) {
      for (int x = 0; x < W; ++x) {
        const float left = 1.0f - (x + 0.5f) / W;
        const QColor c = blindSpotColor((y + 0.5f) / H);
        image.setPixel(x, y, qPremultiply(qRgba(c.red(), c.green(), c.blue(), (int)(0.62f * c.alpha() * left * left))));
      }
    }
    return image;
  }();
  static const QImage mirrored = glow.mirrored(true, false);

  const auto car_state = (*uiState()->sm)["carState"].getCarState();
  const bool there[2] = {car_state.getLeftBlindspot(), car_state.getRightBlindspot()};
  const int wide = std::min(420, width() / 4);
  for (int side = 0; side < 2; ++side) {
    float &on = blind_spot[side];
    on = std::clamp(on + (there[side] ? 0.25f : -0.1f), 0.0f, 1.0f);
    if (on <= 0.0f) continue;
    p.save();
    p.setRenderHint(QPainter::SmoothPixmapTransform);
    p.setOpacity(on);
    p.drawImage(QRect(side == 0 ? 0 : width() - wide, 0, wide, height()), side == 0 ? glow : mirrored);
    p.restore();
  }
}

// GC pilot: a frame around each traffic light that the road camera sees (SignalCamera, selfdrive/modeld/signal_light)
void AnnotatedCameraWidget::drawSignalLights(QPainter &p) {
  // the picture that the lights are found in: s20/jetson/light/wire.py
  constexpr float W = 1344, H = 760, F = 1141.5;
  constexpr double MAX_AGE_S = 0.35;
  const SubMaster &sm = *(uiState()->sm);
  const auto seen = sm["s20SignalLight"].getS20SignalLight();
  if (!view_to_screen || sm.rcv_frame("s20SignalLight") == 0 || sm["longitudinalPlan"].getLongitudinalPlan().getCameraSignalState() == 0 ||
      (nanos_since_boot() - sm.rcv_time("s20SignalLight")) * 1e-9 + seen.getResultAge() > MAX_AGE_S) return;
  p.save();
  p.setRenderHint(QPainter::Antialiasing);
  p.setBrush(Qt::NoBrush);
  for (const auto light : seen.getLights()) {
    if (light.getAge() > 0 || light.getObservations() < 3 || light.getShown() == 0 || light.getCarLamp()) continue;
    QPointF a, b;
    if (!view_to_screen({(light.getX1() - W / 2) / F, (light.getY1() - H / 2) / F, 1}, false, &a) ||
        !view_to_screen({(light.getX2() - W / 2) / F, (light.getY2() - H / 2) / F, 1}, false, &b)) continue;
    const QRectF box = QRectF(a, b).normalized().adjusted(-12, -12, 12, 12);
    p.setPen(QPen(QColor(0, 0, 0, 130), 9));
    p.drawRoundedRect(box, 12, 12);
    p.setPen(QPen(light.getShown() == 1 ? QColor(255, 70, 60) : QColor(50, 225, 110), 5));
    p.drawRoundedRect(box, 12, 12);
  }
  p.restore();
}

void AnnotatedCameraWidget::paintEvent(QPaintEvent *event) {
  UIState *s = uiState();
  SubMaster &sm = *(s->sm);
  const double start_draw_t = millis_since_boot();

  QPainter p(this);

  // Wide or narrow cam dependent on speed: the ultra-wide below 5 m/s (18 km/h), the main camera above 10 m/s
  // (36 km/h), as comma's current UI (WIDE_CAM_MAX_SPEED / ROAD_CAM_MIN_SPEED); 10 / 15 m/s kept the ultra-wide, with
  // the bonnet and the dashboard, up to 54 km/h
  bool has_wide_cam = available_streams.count(VISION_STREAM_WIDE_ROAD);
  if (has_wide_cam) {
    float v_ego = sm["carState"].getCarState().getVEgo();
    if ((v_ego < 5) || available_streams.size() == 1) {
      wide_cam_requested = true;
    } else if (v_ego > 10) {
      wide_cam_requested = false;
    }
    wide_cam_requested = wide_cam_requested && sm["carParams"].getCarParams().getOpenpilotLongitudinalControl();
  }

  if(s->scene.show_driver_camera) {
    CameraWidget::setStreamType(VISION_STREAM_DRIVER);
  }
  else {
    // not by has_wide_cam: the streams are unknown while the view connects to another one, and going back to the
    // main camera for it went on for 10 s (the button asks only when the ultra-wide is there)
    const bool wide = wide_cam_requested || test_wide_cam;
    CameraWidget::setStreamType(wide ? VISION_STREAM_WIDE_ROAD : VISION_STREAM_ROAD);
  }

  p.beginNativePainting();
  CameraWidget::setFrameId(sm["modelV2"].getModelV2().getFrameId());
  CameraWidget::paintGL();
  p.endNativePainting();

  if (!s->scene.show_driver_camera) {
    model.setGlbStyle(glb_onroad);
    model.draw(p, rect());
    dmon.draw(p, rect());
    drawStatusGlow(p);
    drawBlindSpots(p);
    drawSignalLights(p);
    if (glb_onroad) {
      glb_hud.draw(p, rect(), model.glbData());
    } else {
      custom_hud.draw(p, rect());
    }
  }

  double cur_draw_t = millis_since_boot();
  double dt = cur_draw_t - prev_draw_t;
  double fps = fps_filter.update(1. / dt * 1000);
  if (fps < 15) {
    LOGW("slow frame rate: %.2f fps", fps);
  }
  prev_draw_t = cur_draw_t;

  // publish debug msg
  MessageBuilder msg;
  auto m = msg.initEvent().initUiDebug();
  m.setDrawTimeMillis(cur_draw_t - start_draw_t);
  pm->send("uiDebug", msg);
}

void AnnotatedCameraWidget::showEvent(QShowEvent *event) {
  CameraWidget::showEvent(event);

  auto now = millis_since_boot();
  if(now - last_update_params > 1000*5) {
    last_update_params = now;
    ui_update_params(uiState());
  }

  prev_draw_t = millis_since_boot();
}