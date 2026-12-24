#pragma once

// GC pilot: how the Jetson is wired to the phone (Settings > Software, under the big model's switch), each part with
// whether the phone sees it now. Read from the kernel's own lists, so it works without the car running.

#include <QTimer>
#include <QWidget>

#include "common/params.h"

struct WiringState {
  bool usb_known = false;   // the kernel's USB list can be read
  bool hub = false;
  bool charger = false;
  bool panda = false;
  bool lan = false;         // the hub's LAN adapter (as big_model.py lan_interface: eth*)
  int cable = -1;           // its LAN cable: 1 the other end is on, 0 it is not, -1 not known (the adapter is down)
  int lan_usb_speed = 0;    // Mbit/s of the USB the adapter is on, 0 not known
  std::string big_model;    // BigModelState, empty when not driving

  bool operator==(const WiringState &o) const {
    return usb_known == o.usb_known && hub == o.hub && charger == o.charger && panda == o.panda && lan == o.lan &&
           cable == o.cable && lan_usb_speed == o.lan_usb_speed && big_model == o.big_model;
  }
  bool jetson() const { return big_model == "ready" || big_model == "switching" || big_model == "driving"; }
};

class JetsonWiring : public QWidget {
  Q_OBJECT
public:
  explicit JetsonWiring(QWidget *parent = nullptr);

protected:
  void showEvent(QShowEvent *event) override;
  void hideEvent(QHideEvent *event) override;
  void paintEvent(QPaintEvent *event) override;

private:
  void refresh();
  QString hint(QColor &color) const;

  WiringState state;
  QTimer timer;
  Params params;
};
