#include "selfdrive/ui/qt/offroad/jetson_update.h"

#include <QGridLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTimer>
#include <QVBoxLayout>

#include "selfdrive/ui/ui.h"

static const QString GREEN = "#5fd38a", YELLOW = "#f4c21b", RED = "#ff6b5e", MUTED = "#9aa4b0";

static const int ERROR_MS = 8000;  // it stays so long, a status comes every second
static const int KEEP_OPEN_S = 60;

static void setText(QLabel *label, const QString &text, const QString &color) {
  label->setText(text);
  label->setStyleSheet("color: " + color + ";");
}

// parked: the big model stops for a while
static bool mayDisturb() {
  if (!uiState()->scene.started) return true;
  auto cs = (*uiState()->sm)["carState"].getCarState();
  return !uiState()->engaged() && cs.getGearShifter() == cereal::CarState::GearShifter::PARK && std::abs(cs.getVEgo()) < 0.1;
}

JetsonUpdateDialog::JetsonUpdateDialog(QWidget *parent) : DialogBase(parent) {
  setStyleSheet(styleSheet() + R"(
    QLabel { font-size: 46px; }
    #title { font-size: 76px; font-weight: 600; }
    #name { font-size: 54px; font-weight: 600; }
    #log { font-size: 34px; color: #cdd3da; background-color: #15181c; border-radius: 26px; padding: 26px; }
    #go { color: #f4c21b; border: 2px solid rgba(244, 194, 27, 0.45); }
    QPushButton:disabled, #go:disabled { color: #5b646e; background-color: #1d2126; border: none; }
  )");
  QVBoxLayout *layout = new QVBoxLayout(this);
  layout->setContentsMargins(60, 45, 60, 45);
  layout->setSpacing(26);

  QHBoxLayout *top = new QHBoxLayout;
  QLabel *title = new QLabel(tr("Jetson"));
  title->setObjectName("title");
  top->addWidget(title);
  top->addStretch();
  headline = new QLabel;
  top->addWidget(headline);
  layout->addLayout(top);

  QGridLayout *grid = new QGridLayout;
  grid->setVerticalSpacing(14);
  grid->setColumnStretch(1, 1);
  grid->setHorizontalSpacing(60);
  jetlink = addPart(grid, 0, tr("Jetlink (big model)"));
  services = addPart(grid, 1, tr("Jetson helpers"));
  rest = addPart(grid, 2, tr("When the car is off"));
  layout->addLayout(grid);

  log = new QLabel;
  log->setObjectName("log");
  log->setTextFormat(Qt::PlainText);  // what the Jetson says, as it is
  log->setAlignment(Qt::AlignLeft | Qt::AlignBottom);
  log->setMinimumSize(1, 1);  // a long line is cut, not the screen widened
  layout->addWidget(log, 1);

  hint = new QLabel;
  hint->setWordWrap(true);
  layout->addWidget(hint);

  QHBoxLayout *buttons = new QHBoxLayout;
  buttons->setSpacing(30);
  QPushButton *close_btn = new QPushButton(tr("Close"));
  reboot_btn = new QPushButton(tr("Restart the Jetson"));
  rest_btn = new QPushButton(tr("When the car is off"));
  update_btn = new QPushButton(tr("Update all"));
  update_btn->setObjectName("go");
  for (auto *b : {close_btn, reboot_btn, rest_btn, update_btn}) buttons->addWidget(b, 1);
  layout->addLayout(buttons);
  connect(close_btn, &QPushButton::clicked, this, &QDialog::accept);
  connect(reboot_btn, &QPushButton::clicked, [=]() {
    ask("reboot", tr("Restart the Jetson? The phone's own model drives until it is back, about a minute."), tr("Restart"));
  });
  connect(update_btn, &QPushButton::clicked, [=]() {
    ask("update", tr("Update the Jetson? Keep the car parked and the Jetson powered until it is done."), tr("Update"));
  });
  connect(rest_btn, &QPushButton::clicked, this, &JetsonUpdateDialog::chooseRest);
  for (auto *b : {reboot_btn, rest_btn, update_btn}) b->setEnabled(false);
  setText(headline, tr("Looking for the Jetson"), MUTED);

  proc = new QProcess(this);
  proc->setWorkingDirectory("../..");
  connect(proc, &QProcess::readyReadStandardOutput, this, &JetsonUpdateDialog::readLines);
  const auto start = [=]() { proc->start("python3", {"-m", "openpilot.system.npilot.jetson_update"}); };
  connect(proc, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), this, [=]() {  // it does not end by itself
    for (auto *b : {reboot_btn, rest_btn, update_btn}) b->setEnabled(false);
    setText(headline, tr("Looking for the Jetson"), MUTED);
    QTimer::singleShot(2000, this, start);
  });
  start();
}

JetsonUpdateDialog::~JetsonUpdateDialog() {
  proc->disconnect();
  proc->closeWriteChannel();  // it ends by itself; the update goes on
  if (!proc->waitForFinished(300)) {
    proc->kill();
    proc->waitForFinished(1000);
  }
}

JetsonUpdateDialog::Part JetsonUpdateDialog::addPart(QGridLayout *grid, int row, const QString &name) {
  QLabel *title = new QLabel(name);
  title->setObjectName("name");
  Part part{new QLabel, new QLabel};
  grid->addWidget(title, row, 0);
  grid->addWidget(part.version, row, 1);
  grid->addWidget(part.state, row, 2, Qt::AlignRight);
  return part;
}

void JetsonUpdateDialog::ask(const QString &what, const QString &question, const QString &yes) {
  if (!mayDisturb()) {
    ConfirmationDialog::alert(tr("Park the car and disengage first."), this);
    return;
  }
  if (!ConfirmationDialog::confirm(question, yes, this)) return;
  if (!mayDisturb()) return;  // the question can stay open for long
  for (auto *b : {reboot_btn, rest_btn, update_btn}) b->setEnabled(false);
  proc->write((what + "\n").toUtf8());
}

// the relay cuts a minute later (s20/jetson/jetson_rest.py MINUTES)
void JetsonUpdateDialog::chooseRest() {
  const int minutes[] = {0, 4, 9, 14, 19, 29};
  QStringList options;
  QString now;
  for (int m : minutes) {
    options << (m == 0 ? tr("Off") : tr("After %1 minutes (relay set to %2 minutes)").arg(m).arg(m + 1));
    if (m == rest_minutes) now = options.last();
  }
  const int index = options.indexOf(MultiOptionDialog::getSelection(tr("When the car is off"), options, now, this));
  if (index < 0 || minutes[index] == rest_minutes) return;
  ask("rest " + QString::number(minutes[index]),
      minutes[index] == 0 ? tr("Turn it off? Then the Jetson keeps writing until its power is cut.")
                          : tr("Is the off-delay relay in the car and set to %1 minutes? The Jetson finishes writing %2 minutes after the car is off, and the relay then cuts the power.")
                                .arg(minutes[index] + 1).arg(minutes[index]),
      tr("Set"));
}

void JetsonUpdateDialog::showRest(const QJsonObject &o) {
  rest_minutes = o["minutes"].toInt(-1);
  if (rest_minutes < 0) {
    setText(rest.version, "", MUTED);
    setText(rest.state, tr("needs the update"), YELLOW);
  } else if (rest_minutes == 0) {
    setText(rest.version, tr("for the off-delay relay"), MUTED);
    setText(rest.state, tr("off"), MUTED);
  } else if (o["resting"].toBool()) {
    setText(rest.version, tr("It starts again when the phone drives or the Jetson is restarted here."), MUTED);
    setText(rest.state, tr("waits for the cut"), YELLOW);
  } else {
    setText(rest.version, tr("ready for the cut after %1 minutes, relay %2 minutes").arg(rest_minutes).arg(rest_minutes + 1), MUTED);
    if (o["closed"].isNull()) setText(rest.state, tr("on"), GREEN);
    else if (o["closed"].toBool()) setText(rest.state, tr("on, last time safely"), GREEN);
    else setText(rest.state, tr("on, last time cut too early"), YELLOW);
  }
}

void JetsonUpdateDialog::readLines() {
  while (proc->canReadLine()) {
    const QJsonObject o = QJsonDocument::fromJson(proc->readLine()).object();
    if (!o.isEmpty()) show(o);
  }
}

void JetsonUpdateDialog::showPart(const Part &part, const QJsonObject &o, const QString &state, bool updating) {
  const QString have = o["version"].toString(), wanted = o["wanted"].toString();
  const bool same = o["same"].toBool();
  setText(part.version, have.isEmpty() && wanted.isEmpty() ? "" : have.isEmpty() ? tr("older") : same || have == wanted ? have : have + "  →  " + wanted, MUTED);
  if (updating && state == "waiting") setText(part.state, tr("waiting"), MUTED);
  else if (updating && state == "running") setText(part.state, tr("updating"), YELLOW);
  else if (state == "failed") setText(part.state, tr("failed"), RED);
  else if (updating && state == "done") setText(part.state, tr("done"), GREEN);
  else if (state == "done" && !same) setText(part.state, tr("not the phone's"), YELLOW);
  else setText(part.state, same ? tr("newest") : tr("needs the update"), same ? GREEN : YELLOW);
}

// untouched, the settings close and the screen goes off: not while an update is shown, nor for a while with its result.
// Once the car is not parked any more they close as ever
void JetsonUpdateDialog::keepOpen(bool updating) {
  if (!mayDisturb()) {
    if (kept_open) device()->resetInteractiveTimeout();
    kept_open = false;
  } else if (updating || was_updating) {
    device()->resetInteractiveTimeout(KEEP_OPEN_S);
    kept_open = true;
  }
  was_updating = updating;
}

void JetsonUpdateDialog::show(const QJsonObject &o) {
  const QString link = o["link"].toString(), error = o["error"].toString();
  if (link != "ok") {
    if (!mayDisturb()) keepOpen(false);  // else as long as it was: its services start again within an update
    for (auto *b : {reboot_btn, rest_btn, update_btn}) b->setEnabled(false);
    if (was_ok && link != "none") {  // while it starts, its services are not there yet
      setText(headline, tr("Waiting for the Jetson"), YELLOW);
    } else if (link == "old") {
      setText(headline, tr("Not installed yet"), YELLOW);
      setText(hint, tr("Run the install command on the Jetson once. After that it is updated from here."), MUTED);
    } else {
      setText(headline, tr("The Jetson is not connected"), RED);
      setText(hint, tr("Look at its power and its network."), MUTED);
    }
    return;
  }
  if (!error.isEmpty()) {
    setText(hint, error == "in use" ? tr("Another phone is driving with this Jetson.") : tr("The Jetson could not do it. Try again."), RED);
    error_shown.start();
  }
  if (!o.contains("services")) return;
  if (error.isEmpty() && o["asked"].toString() == "reboot") {  // it goes down now
    setText(headline, tr("Waiting for the Jetson"), YELLOW);
    was_ok = true;
    return;
  }
  const QJsonObject parts = o["parts"].toObject();
  const QString state = o["state"].toString();
  const bool updating = state == "running";
  keepOpen(updating);
  showPart(jetlink, o["jetlink"].toObject(), parts["jetlink"].toString(), updating);
  showPart(services, o["services"].toObject(), parts["services"].toString(), updating);
  showRest(o["rest"].toObject());

  const int s = o["seconds"].toInt();
  const QString took = s < 60 ? tr("%1 s").arg(s) : tr("%1 min %2 s").arg(s / 60).arg(s % 60);
  if (updating) setText(headline, tr("Updating") + " · " + took, YELLOW);
  else if (state == "done") setText(headline, tr("Updated") + " · " + took, GREEN);
  else if (state == "failed") setText(headline, tr("The update failed"), RED);
  else setText(headline, tr("connected"), GREEN);

  QStringList lines;
  for (const auto &line : o["lines"].toArray()) lines << line.toString();
  log->setText(lines.join("\n"));

  if (error.isEmpty() && o["asked"].toString() == "status" && (!error_shown.isValid() || error_shown.hasExpired(ERROR_MS))) {
    const bool newest = o["services"].toObject()["same"].toBool() && o["jetlink"].toObject()["same"].toBool();
    if (updating) setText(hint, tr("Do not turn the Jetson off. It goes on when this screen is closed."), YELLOW);
    else if (state == "failed") setText(hint, tr("Check that the Jetson has the internet and try again. If it fails again, take a picture of this screen."), MUTED);
    else if (state == "done" && !newest) setText(hint, tr("The Jetson is newer than this phone: update the phone too (Settings > Software)."), YELLOW);
    else setText(hint, newest ? tr("Everything is up to date.") : tr("The Jetson needs the internet for the update."), MUTED);
  }
  was_ok = true;
  const bool resting = o["rest"].toObject()["resting"].toBool();
  reboot_btn->setEnabled(!updating);
  update_btn->setEnabled(!updating && !resting);
  rest_btn->setEnabled(!updating && !resting && rest_minutes >= 0);
}
