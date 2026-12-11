#pragma once

#include <QColor>
#include <QDateTime>
#include <QProcess>
#include <QPushButton>
#include <QTimer>

// nPilotOS: records the screen with Android's screenrecord (3 minute files)
class ScreenRecoder : public QPushButton {
  Q_OBJECT

public:
  ScreenRecoder(QWidget *parent = 0);
  virtual ~ScreenRecoder();

  void start();
  void stop();
  void toggle();
  bool isRecording() const { return recording; }
  bool blinkOn() const { return blink_on; }
  // GC pilot: a short message on g_blinker's screen right of the left panel (still saving / failed); start and stop are spoken
  QString message() const { return QDateTime::currentMSecsSinceEpoch() < msg_until ? msg : QString(); }
  // GC pilot: the one recorder, so g_blinker's screen blinks its car red while recording (glb_hud.cc)
  static ScreenRecoder *instance;

protected:
  void paintEvent(QPaintEvent*) override;

private:
  bool recording = false;
  bool blink_on = false;
  qint64 android_pid = 0;  // screenrecord's pid, printed by the Android shell that starts it
  QString msg;
  qint64 msg_until = 0;
  void say(const QString &text, int ms = 2500);

  QProcess *proc;
  QTimer *blink_timer;

  void interrupt();
};
