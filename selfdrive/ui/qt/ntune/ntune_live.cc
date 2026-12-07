#include "selfdrive/ui/qt/ntune/ntunewidget.h"

#include "common/params.h"
#include "selfdrive/ui/ui.h"

TorqueLearnState readTorqueLearnState() {
  TorqueLearnState s;
  auto fill = [&](const cereal::LiveTorqueParametersData::Reader &t) {
    s.known = true;
    s.percent = t.getCalPerc();
    s.valid = t.getLiveValid();
    s.latAccelFactor = t.getLatAccelFactorFiltered();
    s.friction = t.getFrictionCoefficientFiltered();
  };

  UIState *ui = uiState();
  if (ui->scene.started && ui->sm->alive("liveTorqueParameters")) {
    fill((*ui->sm)["liveTorqueParameters"].getLiveTorqueParameters());
    return s;
  }

  // 주행 중이 아니면 torqued가 60초마다 저장한 값
  std::string bytes = Params().get("LiveTorqueParameters");
  if (!bytes.empty()) {
    try {
      AlignedBuffer aligned_buf;
      capnp::FlatArrayMessageReader cmsg(aligned_buf.align(bytes.data(), bytes.size()));
      fill(cmsg.getRoot<cereal::Event>().getLiveTorqueParameters());
    } catch (kj::Exception) {
      s = TorqueLearnState();
    }
  }
  return s;
}

bool readCarTorqueDefaults(float *latAccelFactor, float *friction) {
  std::string bytes = Params().get("CarParamsPersistent");
  if (bytes.empty()) return false;
  try {
    AlignedBuffer aligned_buf;
    capnp::FlatArrayMessageReader cmsg(aligned_buf.align(bytes.data(), bytes.size()));
    auto CP = cmsg.getRoot<cereal::CarParams>();
    if (!CP.getLateralTuning().isTorque()) return false;
    *latAccelFactor = CP.getLateralTuning().getTorque().getLatAccelFactor();
    *friction = CP.getLateralTuning().getTorque().getFriction();
    return true;
  } catch (kj::Exception) {
    return false;
  }
}
