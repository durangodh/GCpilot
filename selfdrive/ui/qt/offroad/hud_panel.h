#pragma once

// GC pilot: settings of the HUD phone link (s20/hud/remote_hud.py) and the nav apps (s20/navi/navid.py).
// The values are plain params (s20/navi/params_extra.py); the HUD app takes a change within a second.

#include <QPushButton>
#include <QTimer>
#include <vector>

#include "common/params.h"
#include "selfdrive/ui/qt/widgets/controls.h"

// a choice whose buttons stand for given param values (not 0, 1, 2, ...)
class HudChoice : public MultiButtonControl {
  Q_OBJECT
public:
  HudChoice(const QString &param, const QString &title, const QString &desc,
            const std::vector<QString> &labels, const std::vector<int> &values);
  void refresh();

protected:
  void showEvent(QShowEvent *e) override;

private:
  std::string key;
  std::vector<int> values;
  Params params;
};

// a number with - / + buttons, kept in [lo, hi]
class HudStepper : public AbstractControl {
  Q_OBJECT
public:
  // div > 1: the value is shown divided by it, 2 decimals (x0.01 s as seconds)
  HudStepper(const QString &param, const QString &title, const QString &desc, int step, const QString &unit, int lo, int hi,
             int div = 1);
  void refresh();

protected:
  void showEvent(QShowEvent *e) override;

private:
  int read();
  void change(int delta);

  std::string key;
  int step, lo, hi, div;
  QString unit;
  QLabel *label;
  QPushButton *minus, *plus;
  Params params;
};

class HudPanel : public ListWidget {
  Q_OBJECT
public:
  explicit HudPanel(QWidget *parent = nullptr);

protected:
  void showEvent(QShowEvent *e) override;
  void hideEvent(QHideEvent *e) override;

private:
  void updateStatus();

  LabelControl *status = nullptr;
  QTimer *timer;
  Params params;
};

// GC pilot: Cruise panel, g_blinker's auto-resume (s20/controls/cruise_resume.py) and the nav speed cap
// (s20/navi/planner_hook.py). The values are plain params, read again within a second.
class CruisePanel : public ListWidget {
  Q_OBJECT
public:
  explicit CruisePanel(QWidget *parent = nullptr);
};

// GC pilot: ATC panel: the auto turn control, the ESP32 blinker with its link status and the Bluetooth remote
// GC pilot: g_blinker's UI settings panel (driving screen), without the path width
class UiPanel : public ListWidget {
  Q_OBJECT
public:
  explicit UiPanel(QWidget *parent = nullptr);
};

class NooPanel : public ListWidget {
  Q_OBJECT
public:
  explicit NooPanel(QWidget *parent = nullptr);

protected:
  void showEvent(QShowEvent *e) override;
  void hideEvent(QHideEvent *e) override;

private:
  void updateStatus();
  bool remoteLearningAllowed();
  void learnRemote();

  LabelControl *blinkerStatus = nullptr;
  LabelControl *remoteStatus = nullptr;
  HudChoice *atcMode = nullptr;
  QTimer *timer;
  Params params;
};
