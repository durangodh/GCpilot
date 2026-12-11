#pragma once

#include <QLabel>
#include <QPushButton>

#include "selfdrive/ui/qt/onroad/alerts.h"
#include "selfdrive/ui/qt/onroad/annotated_camera.h"
#include "selfdrive/ui/qt/screenrecorder/screenrecorder.h"

// nPilotOS: the border's round inner corners, over the camera view (the phone's screen has round corners)
class BorderCorners : public QWidget {
public:
  BorderCorners(QWidget *parent, int border, int radius);
  QColor color;
  bool left_bsd = false, right_bsd = false;  // GC pilot: blind spot side bars (as g_blinker)
  bool braking = false;  // GC pilot: the top half red while slowing (TiphTech c3 brake halo)

protected:
  void paintEvent(QPaintEvent *event) override;
  const int border, radius;
};

class OnroadWindow : public QWidget {
  Q_OBJECT

public:
  OnroadWindow(QWidget* parent = 0);

private:
  void paintEvent(QPaintEvent *event);
  OnroadAlerts *alerts;
  AnnotatedCameraWidget *nvg;
  QColor bg = bg_colors[STATUS_DISENGAGED];
  QHBoxLayout* split;
  QPushButton *end_test;  // nPilotOS onroad test from the home screen
  QPushButton *test_cam;  // the onroad test's camera view: main or ultra-wide
  void setTestWideCam(bool wide);
  QLabel *record_dropped;  // nPilotOS: the drive video dropped frames (loggerd)
  ScreenRecoder *recorder = nullptr;  // nPilotOS screen recording (bottom right)
  BorderCorners *corners = nullptr;  // nPilotOS
  int border = UI_BORDER_SIZE;
  bool left_bsd = false, right_bsd = false;  // GC pilot: a car in the blind spot (carState, LCA11)

  // GC pilot (TiphTech c3 brake_halo.h / carrot.cc onroad_halo_state): the border's top half red while slowing:
  // the brake pedal, the cruise asking to slow (accels[0] <= -0.1, off above -0.03), or the car slowing by
  // 0.6 m/s2 or more for 150 ms (off under 0.4 for 400 ms)
  bool updateBraking(const UIState &s);
  bool braking = false;
  bool decel_active = false, cruise_braking = false;
  uint64_t decel_since = 0;

  void resizeEvent(QResizeEvent *event) override;
  void mousePressEvent(QMouseEvent *e) override;
  void mouseDoubleClickEvent(QMouseEvent *e) override;
  void layoutButtons();
  // GC pilot: g_blinker's driving screen (S20GlbOnroad): its border colours, text-only alerts; recording by a tap
  // on the car between the tyre pressures (no recording button, the car blinks red while recording)
  bool glb_onroad = true;
  QColor glbBorderColor(const UIState &s) const;

private slots:
  void offroadTransition(bool offroad);
  void updateState(const UIState &s);
};
