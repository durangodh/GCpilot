#include "selfdrive/ui/qt/offroad/settings.h"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <string>

#include <QDebug>
#include <QFileInfo>
#include <QLabel>

#include "common/params.h"
#include "common/util.h"
#include "selfdrive/ui/ui.h"
#include "selfdrive/ui/qt/offroad/jetson_wiring.h"
#include "selfdrive/ui/qt/util.h"
#include "selfdrive/ui/qt/widgets/controls.h"
#include "selfdrive/ui/qt/widgets/input.h"
#include "system/hardware/hw.h"


// GC pilot: the keys of selfdrive/modeld/driving_models.py (default first), and their names
static const QStringList MODEL_KEYS = {"default", "kmodel_nav"};

static QStringList modelNames() {
  return {SoftwarePanel::tr("Default (Scarab)"), "K-model Nav"};
}

void SoftwarePanel::checkForUpdates() {
  std::system("pkill -SIGUSR1 -f system.updated.updated");
}

SoftwarePanel::SoftwarePanel(QWidget* parent) : ListWidget(parent) {
  onroadLbl = new QLabel(tr("Updates are only available while openpilot is not engaged."));
  onroadLbl->setStyleSheet("font-size: 50px; font-weight: 400; text-align: left; padding-top: 30px; padding-bottom: 30px;");
  addItem(onroadLbl);

  // current version
  versionLbl = new LabelControl(tr("Current Version"), "");
  addItem(versionLbl);

  // npilot: CHECK, then UPDATE once there is one: updated (UserRequest.INSTALL, SIGUSR2) downloads it and reboots into it while
  // the car is off. With the car on (not engaged) a downloaded update waits and the button turns into INSTALL.
  updateBtn = new ButtonControl(tr("Update"), tr("CHECK"));
  updateBtn->makePrimary();
  connect(updateBtn, &ButtonControl::clicked, [=]() {
    updateBtn->setEnabled(false);
    if (updateBtn->text() == tr("INSTALL")) {
      params.putBool("DoReboot", true);
    } else if (updateBtn->text() == tr("UPDATE")) {
      updateBtn->setValue(tr("starting..."));
      std::system("pkill -SIGUSR2 -f system.updated.updated");
    } else {
      updateBtn->setValue(tr("starting..."));
      checkForUpdates();
    }
  });
  addItem(updateBtn);

  // branch selecting
  targetBranchBtn = new ButtonControl(tr("Target Branch"), tr("SELECT"));
  connect(targetBranchBtn, &ButtonControl::clicked, [=]() {
    auto current = params.get("GitBranch");
    QStringList branches = QString::fromStdString(params.get("UpdaterAvailableBranches")).split(",");
    for (QString b : {current.c_str(), "devel-staging", "devel", "nightly", "nightly-dev", "master"}) {
      auto i = branches.indexOf(b);
      if (i >= 0) {
        branches.removeAt(i);
        branches.insert(0, b);
      }
    }

    QString cur = QString::fromStdString(params.get("UpdaterTargetBranch"));
    QString selection = MultiOptionDialog::getSelection(tr("Select a branch"), branches, cur, this);
    if (!selection.isEmpty()) {
      params.put("UpdaterTargetBranch", selection.toStdString());
      targetBranchBtn->setValue(QString::fromStdString(params.get("UpdaterTargetBranch")));
      checkForUpdates();
    }
  });
  if (!params.getBool("IsTestedBranch")) {
    addItem(targetBranchBtn);
  }
  // npilot: 버튼에 브랜치 이름, 설명은 바꿀 때 무슨 일이 일어나는지
  targetBranchBtn->setDescription(tr("Changing it downloads that branch and installs it on reboot."));

  // GC pilot: the driving model. While not engaged, model_prep downloads and builds a chosen model and then switches to
  // it; a ready model chosen while driving (not engaged) replaces the running one at once (manager restarts modeld)
  modelBtn = new ButtonControl(tr("Driving Model"), tr("SELECT"));
  connect(modelBtn, &ButtonControl::clicked, this, &SoftwarePanel::selectModel);
  addItem(modelBtn);

  bigModelToggle = new ParamControl("BigModelEnabled", tr("Big model (Jetson)"), "", "", this);
  addItem(bigModelToggle);
  jetsonWiring = new JetsonWiring(this);
  addItem(jetsonWiring);
  connect(bigModelToggle, &ToggleControl::toggleFlipped, [=](bool on) { jetsonWiring->setVisible(on); });

  // GC pilot: the Mapbox key for the K-model Nav's route map (selfdrive/navigation/mapsd.py, MapboxToken); the eye
  // button hides it while typed, and once saved only whether one is saved is shown
  mapboxBtn = new ButtonControl(tr("Map key"), tr("ENTER"),
                                tr("The Mapbox key the K-model Nav's map is drawn with. Without it the map stays black."));
  connect(mapboxBtn, &ButtonControl::clicked, [=]() {
    const QString key = InputDialog::getText(tr("Enter the Mapbox key"), this, tr("It starts with pk."), true, 1).trimmed();
    if (!key.isEmpty()) {
      params.put("MapboxToken", key.toStdString());
      updateLabels();
    }
  });
  addItem(mapboxBtn);

  // uninstall button
  if (QFileInfo::exists("/etc/npilot-rootfs-version")) {
    auto deleteBtn = new ButtonControl(tr("Delete openpilot"), tr("DELETE"), tr("Opens the install screen, for example to change the repository."));
    connect(deleteBtn, &ButtonControl::clicked, [=]() {
      if (uiState()->engaged()) {
        ConfirmationDialog::alert(tr("Disengage to Delete openpilot"), this);
        return;
      }
      const QString text = QString("<p style='font-size: 64px; font-weight: 700;'>%1</p><p><b>%2</b>: %3</p><p><b>%4</b>: %5</p><p>%6</p>").arg(
        tr("Delete openpilot?"),
        tr("Deleted"),
        tr("The openpilot program (/data/openpilot), all settings (options, selected car, language, nTune), learned values (camera calibration, steering torque, steering lag, vehicle parameters), and the GitHub login"),
        tr("Kept"),
        tr("Drive logs and videos"),
        tr("The device reboots after deleting and opens the install screen. Enter the repository there to install again."));
      ConfirmationDialog d(text, tr("Delete"), tr("Cancel"), true, this);
      if (d.exec() && !uiState()->engaged()) {
        params.putBool("DoUninstall", true);
      }
    });
    addItem(deleteBtn);
  } else {
    auto uninstallBtn = new ButtonControl(tr("Uninstall %1").arg(getBrand()), tr("UNINSTALL"));
    connect(uninstallBtn, &ButtonControl::clicked, [&]() {
      if (ConfirmationDialog::confirm(tr("Are you sure you want to uninstall?"), tr("Uninstall"), this)) {
        params.putBool("DoUninstall", true);
      }
    });
    addItem(uninstallBtn);
  }

  fs_watch = new ParamWatcher(this);
  QObject::connect(fs_watch, &ParamWatcher::paramChanged, [=](const QString &param_name, const QString &param_value) {
    updateLabels();
  });

  connect(uiState(), &UIState::offroadTransition, [=](bool offroad) {
    is_onroad = !offroad;
    updateLabels();
  });
  connect(uiState(), &UIState::engagedChanged, [=](bool en) {
    engaged = en;
    updateLabels();
  });

  updateLabels();
}

void SoftwarePanel::selectModel() {
  if (uiState()->engaged()) {
    ConfirmationDialog::alert(tr("Disengage to change the driving model"), this);
    return;
  }
  const QStringList names = modelNames();
  const int cur = std::max(0, (int)MODEL_KEYS.indexOf(QString::fromStdString(params.get("DrivingModel"))));
  const QString selection = MultiOptionDialog::getSelection(tr("Select a driving model"), names, names[cur], this);
  const int index = names.indexOf(selection);
  if (index < 0 || index == cur) {
    return;
  }
  const QString key = MODEL_KEYS[index];
  const QStringList ready = QString::fromStdString(params.get("DrivingModelReady")).split(",", Qt::SkipEmptyParts);
  if (!is_onroad || (index != 0 && !ready.contains(key))) {
    // not ready yet: model_prep gets it ready while not engaged and then switches to it
    params.put("DrivingModel", key.toStdString());
  } else if (ConfirmationDialog::confirm(tr("Driving assistance stops for a few seconds while the model changes. Change it now?"), tr("Change"), this) &&
             !uiState()->engaged()) {
    params.put("DrivingModel", key.toStdString());
    params.putBool("DrivingModelRestart", true);
  }
  updateLabels();
}

void SoftwarePanel::updateModelLabel(bool blocked) {
  const QStringList names = modelNames();
  const QString key = QString::fromStdString(params.get("DrivingModel"));
  const int index = std::max(0, (int)MODEL_KEYS.indexOf(key));
  const QStringList ready = QString::fromStdString(params.get("DrivingModelReady")).split(",", Qt::SkipEmptyParts);
  const QString prep = QString::fromStdString(params.get("DrivingModelPrep"));
  const QString active = QString::fromStdString(params.get("DrivingModelActive"));
  modelBtn->setText(names[index]);
  modelBtn->setEnabled(!blocked);

  QString desc = tr("The model that drives. The k-model is a model comma is still testing.");
  if (is_onroad && MODEL_KEYS.contains(active)) {
    desc += "\n" + tr("Driving now with: %1").arg(names[MODEL_KEYS.indexOf(active)]);
  }
  if (index == 0) {
    modelBtn->setBadge(tr("OK"), "#4fbf6c");  // the default is always built (scons)
  } else if (blocked && (prep.startsWith("download") || prep == "build")) {
    modelBtn->setBadge(tr("Paused"), "#f4c21b");
    desc += "\n" + tr("Paused while engaged; it starts again once disengaged.");
  } else if (prep.startsWith("download")) {
    modelBtn->setBadge(tr("Downloading %1%").arg(prep.section(' ', 1, 1)), "#f4c21b");
    desc += "\n" + tr("Downloading the model (70 MB).");
  } else if (prep == "build") {
    modelBtn->setBadge(tr("Preparing"), "#f4c21b");
    desc += "\n" + tr("Preparing it for this phone (a few minutes). It changes over by itself once ready.");
  } else if (prep.startsWith("failed")) {
    modelBtn->setBadge(tr("Failed"), "#ff7b7f");
    const QString stage = prep.section(' ', 1, 1);
    const QString reason = prep.section(' ', 2);  // model_prep's short reason: "ReadTimeout", "HTTP 403"
    desc += "\n" + (stage == "space" ? tr("Not enough storage (about 200 MB needed).") :
                    stage == "download" ? tr("Could not download it. Check the internet connection; it goes on in 30 seconds.") :
                                          tr("Could not prepare it for this phone; it tries again in 5 minutes."));
    if (!reason.isEmpty()) {
      desc += " (" + reason + ")";
    }
  } else if (ready.contains(key)) {
    modelBtn->setBadge(tr("OK"), "#4fbf6c");
  } else {
    modelBtn->setBadge(tr("Not ready"), "#ff7b7f");
    desc += "\n" + tr("Starts downloading in a moment (while not engaged).");
  }
  modelBtn->setDescription(desc);
}

void SoftwarePanel::updateBigModelLabel() {
  QString desc = tr("Drives with comma's big model on a Jetson connected with a LAN cable. The phone's own model drives first; once the Jetson is ready, it takes over when you disengage. When the Jetson stops, the phone's model drives. A change applies from the next start.");
  const std::string state = is_onroad ? params.get("BigModelState") : "";  // selfdrive/modeld/big_model.py
  if (state == "connecting") {
    desc += "\n" + tr("The phone's model drives now. Connecting to the Jetson; if this stays, check its power and the LAN cable.");
  } else if (state == "ready") {
    desc += "\n" + tr("The Jetson is ready. It takes over when you disengage.");
  } else if (state == "switching") {
    desc += "\n" + tr("Changing to the Jetson. You can engage in a few seconds.");
  } else if (state == "driving") {
    desc += "\n" + tr("Driving now with the Jetson.");
  } else if (state == "off") {
    desc += "\n" + tr("The Jetson stopped several times, so the phone's model drives until the next start. Check its power and the LAN cable.");
  }
  bigModelToggle->setDescription(desc);
  jetsonWiring->setVisible(params.getBool("BigModelEnabled"));
}

void SoftwarePanel::showEvent(QShowEvent *event) {
  updateLabels();
}

void SoftwarePanel::updateLabels() {
  // add these back in case the files got removed
  fs_watch->addParam("LastUpdateTime");
  fs_watch->addParam("UpdateFailedCount");
  fs_watch->addParam("UpdaterState");
  fs_watch->addParam("UpdateAvailable");
  for (const char *key : {"DrivingModel", "DrivingModelPrep", "DrivingModelReady", "DrivingModelActive", "BigModelState"}) {
    fs_watch->addParam(key);
  }

  if (!isVisible()) {
    return;
  }

  mapboxBtn->setValue(params.get("MapboxToken").empty() ? tr("None") : tr("Saved"));

  // npilot: updater runs offroad, and onroad while not engaged (process_config not_engaged)
  const bool blocked = is_onroad && engaged;
  onroadLbl->setVisible(blocked);
  updateBtn->setVisible(!blocked);

  // check, download and install
  QString updater_state = QString::fromStdString(params.get("UpdaterState"));
  bool failed = std::atoi(params.get("UpdateFailedCount").c_str()) > 0;
  const bool ready = params.getBool("UpdateAvailable");  // downloaded, installs on reboot
  // npilot: 상태 문장은 설명에, 오른쪽에는 짧은 배지(최신·새 버전·실패)
  if (updater_state != "idle") {
    updateBtn->setEnabled(false);
    updateBtn->setDescription(updater_state);
    updateBtn->setBadge("", "");
  } else {
    if (ready && is_onroad) {
      updateBtn->setText(tr("INSTALL"));
      updateBtn->setDescription(QString::fromStdString(params.get("UpdaterNewDescription")));
      updateBtn->setBadge(tr("Ready"), "#f4c21b");
    } else if (failed) {
      updateBtn->setText(tr("CHECK"));
      updateBtn->setDescription(tr("failed to check for update"));
      updateBtn->setBadge(tr("Failed"), "#ff7b7f");
    } else if (ready) {
      updateBtn->setText(tr("UPDATE"));
      updateBtn->setDescription(QString::fromStdString(params.get("UpdaterNewDescription")));
      updateBtn->setBadge(tr("New"), "#f4c21b");
    } else if (params.getBool("UpdaterFetchAvailable")) {
      updateBtn->setText(tr("UPDATE"));
      updateBtn->setDescription(tr("update available"));
      updateBtn->setBadge(tr("New"), "#f4c21b");
    } else {
      QString lastUpdate = tr("never");
      auto tm = params.get("LastUpdateTime");
      if (!tm.empty()) {
        lastUpdate = timeAgo(QDateTime::fromString(QString::fromStdString(tm + "Z"), Qt::ISODate));
      }
      updateBtn->setText(tr("CHECK"));
      updateBtn->setDescription(tr("Last checked %1").arg(lastUpdate));
      updateBtn->setBadge(tr("Up to date"), "#4fbf6c");
    }
    updateBtn->setEnabled(true);
  }
  const QString target_branch = QString::fromStdString(params.get("UpdaterTargetBranch"));
  targetBranchBtn->setText(target_branch.isEmpty() ? tr("SELECT") : target_branch);
  updateModelLabel(blocked);
  updateBigModelLabel();
  targetBranchBtn->setEnabled(!blocked);  // npilot: 브랜치를 고르면 바로 확인을 보내므로 업데이터가 도는 동안(인게이지 아님)만

  // current version: "0.11.4 / ch3-model / 5d45910 / Nov 29" -> 값은 커밋, 설명은 버전·날짜
  const QStringList parts = QString::fromStdString(params.get("UpdaterCurrentDescription")).split(" / ");
  if (parts.size() >= 4) {
    versionLbl->setText(parts[2]);
    versionLbl->setDescription(QString("openpilot %1 · %2").arg(parts[0], parts[3]));
  } else {
    versionLbl->setText(parts.join(" / "));
    versionLbl->setDescription("");
  }

  update();
}
