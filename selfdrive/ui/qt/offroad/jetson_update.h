#pragma once

// Settings > Jetlink > Jetson update: the versions on the Jetson, and its update as it goes on (system/npilot/jetson_update.py).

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

  QProcess *proc;
  Part parallax, jetlink;
  QLabel *headline, *log, *hint;
  QPushButton *reboot_btn, *update_btn;
  bool was_ok = false;  // the Jetson has answered since this opened
};
