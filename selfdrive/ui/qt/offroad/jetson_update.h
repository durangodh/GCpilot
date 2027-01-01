#pragma once

// Settings > Jetlink > Jetson: its versions, its update as it goes on, and what it does when the car is off
// (system/npilot/jetson_update.py).

#include <QElapsedTimer>
#include <QJsonObject>
#include <QLabel>
#include <QProcess>
#include <QPushButton>

#include "selfdrive/ui/qt/widgets/input.h"

class JetsonUpdateDialog : public DialogBase {
  Q_OBJECT

public:
  explicit JetsonUpdateDialog(QWidget *parent);
  ~JetsonUpdateDialog();

private:
  struct Part {
    QLabel *version, *state;
  };
  Part addPart(class QGridLayout *grid, int row, const QString &name);
  void readLines();
  void show(const QJsonObject &o);
  void showPart(const Part &part, const QJsonObject &o, const QString &state, bool updating);
  void ask(const QString &what, const QString &question, const QString &yes);
  void showRest(const QJsonObject &rest);
  void chooseRest();
  void keepOpen(bool updating);

  QProcess *proc;
  Part services, jetlink, rest;
  QLabel *headline, *log, *hint;
  QPushButton *reboot_btn, *rest_btn, *update_btn;
  int rest_minutes = -1;  // as set on the Jetson, -1: it does not know it yet
  QElapsedTimer error_shown;
  bool was_ok = false;  // the Jetson has answered since this opened
  bool was_updating = false, kept_open = false;
};
