#pragma once

#include <memory>

#include <QElapsedTimer>
#include <QTimer>

#include "cereal/messaging/messaging.h"
#include "selfdrive/ui/qt/widgets/cameraview.h"

// Settings → Device → Mount angle, for fitting a new mount: the road camera with the phone's tilt from its
// accelerometer and openpilot's calibration limits, live. While it is open S20MountView makes the manager run the
// camera and the accelerometer offroad (process_config.py), so it works without the panda. A tap closes it.
class MountViewWindow : public CameraWidget {
  Q_OBJECT

public:
  explicit MountViewWindow(QWidget *parent);

signals:
  void done();

protected:
  mat4 calcFrameMatrix() override;
  void showEvent(QShowEvent *event) override;
  void hideEvent(QHideEvent *event) override;
  void paintGL() override;

private:
  void readSensor();
  void drawGuide(QPainter &p);

  Params params;
  QTimer timer;
  QElapsedTimer shown, last_g;
  std::unique_ptr<Context> ctx;
  std::unique_ptr<SubSocket> accel;
  AlignedBuffer aligned;
  bool have_g = false;
  double g[3] = {};
};
