#include "selfdrive/ui/qt/offroad/screen_brightness.h"

#include <algorithm>
#include <cmath>

#include <QStringList>
#include <QVBoxLayout>

static const int STEP = 10, MIN_PCT = 10, MAX_PCT = 100;

// the UI runs in the Ubuntu chroot; Android's own root is /proc/1/root (as the Wi-Fi status)
static QStringList androidCommand(const QStringList &args) {
  return QStringList{"-n", "chroot", "/proc/1/root"} + args;
}

// Android's screen_brightness is 0..255
static int to_android(int pct) { return std::clamp((int)std::lround(pct * 255.0 / 100.0), 1, 255); }
static int to_percent(int v) { return std::clamp((int)std::lround(v * 100.0 / 255.0), 0, 100); }

BrightnessLevel::BrightnessLevel(const QString &title, const QString &desc) : AbstractControl(title, desc, "") {
  const QString btn_style = R"(
    QPushButton {
      font-size: 52px;
      font-weight: 600;
      color: #eef1f4;
      background-color: #262b31;
      border-radius: 18px;
    }
    QPushButton:pressed {
      background-color: #3a4149;
    }
    QPushButton:disabled {
      color: #4a525c;
    }
  )";
  minus = new QPushButton("−", this);
  plus = new QPushButton("+", this);
  for (auto b : {minus, plus}) {
    b->setFixedSize(120, 96);
    b->setStyleSheet(btn_style);
  }
  label = new QLabel(this);
  label->setAlignment(Qt::AlignCenter);
  label->setMinimumWidth(220);
  label->setStyleSheet(controlValueStyle());
  hlayout->addWidget(minus, 0, Qt::AlignVCenter);
  hlayout->addWidget(label, 0, Qt::AlignVCenter);
  hlayout->addWidget(plus, 0, Qt::AlignVCenter);
  QObject::connect(minus, &QPushButton::clicked, [=]() { emit stepped(-STEP); });
  QObject::connect(plus, &QPushButton::clicked, [=]() { emit stepped(STEP); });
}

void BrightnessLevel::setPercent(int pct) {
  label->setText(QString::number(pct) + " %");
}

void BrightnessLevel::setActive(bool on) {
  minus->setEnabled(on);
  plus->setEnabled(on);
}

ScreenBrightness::ScreenBrightness(QWidget *parent) : QWidget(parent) {
  QVBoxLayout *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(0);

  mode = new MultiButtonControl(tr("Screen brightness"),
                                tr("Auto: the phone follows its light sensor. Manual: the level below."),
                                "", {tr("Auto"), tr("Manual")}, 200);
  level = new BrightnessLevel(tr("Manual brightness"), tr("Used when the brightness is manual."));
  layout->addWidget(mode);
  layout->addWidget(level);

  QObject::connect(mode, &MultiButtonControl::buttonClicked, [=](int id) {
    automatic = (id == 0);
    put("screen_brightness_mode", automatic ? 1 : 0);
    if (!automatic) put("screen_brightness", to_android(percent));
    level->setActive(!automatic);
  });
  QObject::connect(level, &BrightnessLevel::stepped, [=](int delta) {
    if (automatic) return;
    // from the shown level, on the step grid
    int base = (int)std::lround(percent / (double)STEP) * STEP;
    percent = std::clamp(base + delta, MIN_PCT, MAX_PCT);
    level->setPercent(percent);
    put("screen_brightness", to_android(percent));
  });

  proc = new QProcess(this);
  QObject::connect(proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), [=](int code, QProcess::ExitStatus st) {
    if (st == QProcess::NormalExit && code == 0) parse(QString::fromUtf8(proc->readAllStandardOutput()));
  });
  level->setPercent(percent);
  level->setActive(false);
}

void ScreenBrightness::showEvent(QShowEvent *e) {
  QWidget::showEvent(e);
  read();
}

void ScreenBrightness::read() {
  if (proc->state() != QProcess::NotRunning) return;
  proc->start("sudo", androidCommand({"/system/bin/sh", "-c",
              "/system/bin/cmd settings get system screen_brightness_mode; /system/bin/cmd settings get system screen_brightness"}));
}

void ScreenBrightness::parse(const QString &out) {
  QStringList lines = out.split('\n', QString::SkipEmptyParts);
  if (lines.size() < 2) return;
  bool ok_mode = false, ok_level = false;
  int m = lines[0].trimmed().toInt(&ok_mode);
  int v = lines[1].trimmed().toInt(&ok_level);
  if (ok_mode) {
    automatic = (m == 1);
    mode->setCheckedButton(automatic ? 0 : 1);
    level->setActive(!automatic);
  }
  if (ok_level) {
    percent = std::max(to_percent(v), MIN_PCT);
    level->setPercent(percent);
  }
}

void ScreenBrightness::put(const QString &name, int value) {
  QProcess::startDetached("sudo", androidCommand({"/system/bin/cmd", "settings", "put", "system", name, QString::number(value)}));
}
