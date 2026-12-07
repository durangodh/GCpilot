#pragma once

// GC pilot: the phone's screen brightness, auto or manual, set through Android (the UI does not drive the backlight
// on the phone ROM: Android owns it). Android keeps the setting across reboots.

#include <QLabel>
#include <QProcess>
#include <QPushButton>
#include <QWidget>

#include "selfdrive/ui/qt/widgets/controls.h"

class BrightnessLevel : public AbstractControl {
  Q_OBJECT
public:
  BrightnessLevel(const QString &title, const QString &desc);
  void setPercent(int pct);
  void setActive(bool on);

signals:
  void stepped(int delta);

private:
  QLabel *label;
  QPushButton *minus, *plus;
};

class ScreenBrightness : public QWidget {
  Q_OBJECT
public:
  explicit ScreenBrightness(QWidget *parent = nullptr);

protected:
  void showEvent(QShowEvent *e) override;

private:
  void read();
  void parse(const QString &out);
  void put(const QString &name, int value);

  MultiButtonControl *mode;
  BrightnessLevel *level;
  QProcess *proc;
  bool automatic = true;
  int percent = 50;
};
