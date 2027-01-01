#pragma once

#include <QVBoxLayout>
#include <memory>

#include "selfdrive/ui/qt/onroad/buttons.h"
#include "selfdrive/ui/qt/onroad/driver_monitoring.h"
#include "selfdrive/ui/qt/onroad/model.h"
#include "selfdrive/ui/qt/widgets/cameraview.h"

#include "selfdrive/ui/qt/onroad/custom_hud.h"
#include "selfdrive/ui/qt/onroad/glb_hud.h"

// GC pilot: the blind spot light's yellow at a height of the screen, 0 top to 1 bottom
QColor blindSpotColor(float at);
// how much of the border's status colour there is at a height, and whether it is a warning's
float statusStrength(float at);
bool isWarningColor(const QColor &color);

class AnnotatedCameraWidget : public CameraWidget {
  Q_OBJECT

public:
  explicit AnnotatedCameraWidget(VisionStreamType type, QWidget* parent = 0);
  void updateState(const UIState &s);
  // nPilotOS onroad test: the ultra-wide camera's view (the test has no car, so the speed never picks it)
  bool test_wide_cam = false;
  QColor status_color = Qt::black;  // the border's
  bool hasWideCam() const { return available_streams.count(VISION_STREAM_WIDE_ROAD) > 0; }

private:
  QVBoxLayout *main_layout;
  DriverMonitorRenderer dmon;
  //HudRenderer hud;
  ModelRenderer model;
  std::unique_ptr<PubMaster> pm;

  int skip_frame_count = 0;
  bool wide_cam_requested = false;

protected:
  void paintGL() override;
  void initializeGL() override;
  void showEvent(QShowEvent *event) override;
  mat4 calcFrameMatrix() override;

  double prev_draw_t = 0;
  FirstOrderFilter fps_filter;

  void paintEvent(QPaintEvent *event) override;

private:
  uint64_t last_update_params = 0;
  CustomHudRenderer custom_hud;
  // GC pilot: g_blinker's driving screen (S20GlbOnroad 1, the default) or the HUD above (0)
  GlbHudRenderer glb_hud;
  bool glb_onroad = true;
  void drawBlindSpots(QPainter &p);
  void drawStatusGlow(QPainter &p);
  void drawSignalLights(QPainter &p);
  ModelRenderer::Projection view_to_screen;  // a direction of the main camera's view (x right, y down, z forward); nPilotOS only
  float blind_spot[2] = {};  // left, right: how much of the glow there is

  QPoint startPos;
};
