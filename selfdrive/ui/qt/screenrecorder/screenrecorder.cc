#include "selfdrive/ui/qt/screenrecorder/screenrecorder.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QPainter>

#include "selfdrive/ui/ui.h"
#include "system/hardware/hw.h"

// rlog(~/.comma/media/0/realdata) 옆 ~/.comma/media/0/videos. screenrecord는 Android 쪽에서 돌므로
// chroot의 경로 앞에 rootfs 위치(npilot-start.sh의 ROOT)를 붙여 넘긴다.
static const QString VIDEO_DIR = QString::fromStdString(Path::comma_home()) + "/media/0/videos";
static const QString ANDROID_ROOTFS = "/data/npilot/rootfs";
// GC pilot: what screenrecord printed and how it ended, to see why no file was made (SFTP: /tmp)
static const QString LOG_FILE = "/tmp/gc_screenrecord.log";

static void logLine(const QString &line) {
  QFile f(LOG_FILE);
  if (f.size() > 64 * 1024) f.remove();
  if (f.open(QIODevice::WriteOnly | QIODevice::Append)) {
    f.write((QDateTime::currentDateTime().toString("MM-dd HH:mm:ss ") + line.trimmed() + "\n").toUtf8());
  }
}

ScreenRecoder *ScreenRecoder::instance = nullptr;

ScreenRecoder::ScreenRecoder(QWidget *parent) : QPushButton(parent) {
  instance = this;
  const int size = 190;
  setFixedSize(size, size);
  setFocusPolicy(Qt::NoFocus);

  proc = new QProcess(this);
  proc->setProcessChannelMode(QProcess::MergedChannels);
  QObject::connect(proc, &QProcess::readyReadStandardOutput, [=]() {
    while (android_pid == 0 && proc->canReadLine()) {
      const QString line = QString::fromUtf8(proc->readLine());
      logLine(line);
      android_pid = line.trimmed().toLongLong();
    }
    const QByteArray out = proc->readAll();
    if (!out.trimmed().isEmpty()) logLine(QString::fromUtf8(out));
    // stopped before the pid arrived
    if (android_pid > 0 && !recording) interrupt();
  });
  QObject::connect(proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), [=](int code, QProcess::ExitStatus st) {
    android_pid = 0;
    logLine(QString("ended: code %1%2").arg(code).arg(st == QProcess::NormalExit ? "" : " (crashed)"));
    if (recording) {
      recording = false;
      // screenrecord's 3 minute limit ends a file: continue in a new one
      if (st == QProcess::NormalExit && code == 0) {
        start();
      } else {
        blink_timer->stop();
        say(QString::fromUtf8("화면 녹화 실패"));
        update();
      }
    }
  });

  blink_timer = new QTimer(this);
  QObject::connect(blink_timer, &QTimer::timeout, [=]() {
    blink_on = !blink_on;
    update();
  });

  QObject::connect(this, &QPushButton::clicked, [=]() { toggle(); });
  QObject::connect(uiState(), &UIState::offroadTransition, [=](bool offroad) {
    if (offroad) {
      stop();
    }
  });
}

ScreenRecoder::~ScreenRecoder() {
  stop();
  if (instance == this) instance = nullptr;
}

void ScreenRecoder::paintEvent(QPaintEvent *event) {
  QRect r = QRect(0, 0, width(), height());
  r -= QMargins(5, 5, 5, 5);
  QPainter p(this);
  p.setRenderHint(QPainter::Antialiasing);
  // GC pilot: no outer ring, only the inner button (on request)

  r -= QMargins(40, 40, 40, 40);
  p.setPen(Qt::NoPen);

  QColor bg = recording && blink_on ? QColor::fromRgbF(1, 0, 0, 0.6) : QColor::fromRgbF(0, 0, 0, 0.3);
  p.setBrush(QBrush(bg));
  p.drawEllipse(r);
}

void ScreenRecoder::say(const QString &text, int ms) {
  msg = text;
  msg_until = QDateTime::currentMSecsSinceEpoch() + ms;
}

// GC pilot: soundd says it (selfdrive/ui/soundd.py VOICE_FILE: "<seq> <name>")
static void sayVoice(const char *name) {
  static qint64 seq = QDateTime::currentMSecsSinceEpoch();
  QFile f("/dev/shm/s20_voice");
  if (f.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
    f.write(QString("%1 %2\n").arg(++seq).arg(name).toUtf8());
  }
}

void ScreenRecoder::toggle() {
  if (!recording) {
    if (proc->state() != QProcess::NotRunning) {
      // the last file is still being saved: tell the driver instead of doing nothing
      say(QString::fromUtf8("저장 중 · 잠시 후 다시"));
      return;
    }
    start();
    sayVoice("start_record");  // "녹화를 시작합니다"
  } else {
    stop();
    sayVoice("stop_record");  // "녹화를 종료합니다"
  }
}

void ScreenRecoder::start() {
  // the previous screenrecord is still finishing its file
  if (recording || proc->state() != QProcess::NotRunning)
    return;

  // 폴더는 npilot 소유로 여기서 만든다.
  QDir().mkpath(VIDEO_DIR);
  // 출력하는 pid는 screenrecord 것이고, 파일 이름의 시각은 Android의 date로 현지 시각이 된다.
  // screenrecord(root)가 만든 파일은 끝난 뒤 npilot(1000) 소유로 넘겨 sudo 없이 읽고 지울 수 있게 한다.
  // GC pilot: the folder through this UI's own /proc/<pid>/root (same pids in the chroot): Android's
  // /data/npilot/rootfs<dir> was a different folder on the phone (screenrecord ended well, the chroot's folder stayed
  // empty), as the chroot's mounts are not Android's. The fixed place only when that is not there
  const QString cmd = QString("d=/proc/%3/root%2; [ -d $d ] || d=%1%2; echo \"dir $d\"; "
                              "[ -d $d ] || { echo \"no folder $d\"; exit 3; }; f=$d/$(date +%Y%m%d-%H%M%S).mp4 && "
                              "{ /system/bin/screenrecord $f & p=$!; echo $p; wait $p; r=$?; chown 1000:1000 $f; "
                              "ls -l $f; exit $r; }")
                          .arg(ANDROID_ROOTFS, VIDEO_DIR).arg(QCoreApplication::applicationPid());
  logLine("start: " + cmd);

  recording = true;
  blink_on = true;
  android_pid = 0;
  proc->start("sudo", {"-n", "chroot", "/proc/1/root", "/system/bin/sh", "-c", cmd});
  blink_timer->start(500);
  update();
}

void ScreenRecoder::stop() {
  if (recording) {
    recording = false;
    blink_timer->stop();
    update();
    interrupt();
  }
}

// SIGINT lets screenrecord finish the mp4 (other signals leave it unplayable)
void ScreenRecoder::interrupt() {
  if (android_pid > 0) {
    QProcess::startDetached("sudo", {"-n", "kill", "-INT", QString::number(android_pid)});
  }
}
