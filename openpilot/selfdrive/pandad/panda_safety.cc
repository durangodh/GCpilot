#include "selfdrive/pandad/pandad.h"
#include "openpilot/cereal/messaging/messaging.h"
#include "common/swaglog.h"

void PandaSafety::configureSafetyMode(bool is_onroad) {
  if (is_onroad && !safety_configured_) {
    // s20: pandad started again during a drive (the USB panda dropped out and came back within the panda's heartbeat
    // time): the panda still runs this drive's safety mode, keep it. ELM327 first, as on a new drive, would switch the
    // harness relay to the car's camera and back, and the car chimes a warning
    if (!initialized_ && getenv("S20") != nullptr && pandaHasCarSafety()) {
      initialized_ = true;
      safety_configured_ = true;
      return;
    }
    updateMultiplexingMode();

    auto car_params = fetchCarParams();
    if (!car_params.empty()) {
      LOGW("got %lu bytes CarParams", car_params.size());
      setSafetyMode(car_params);
      safety_configured_ = true;
    }
  } else if (!is_onroad) {
    initialized_ = false;
    safety_configured_ = false;
    log_once_ = false;
  }
}

void PandaSafety::updateMultiplexingMode() {
  // Initialize to ELM327 without OBD multiplexing for initial fingerprinting
  if (!initialized_) {
    prev_obd_multiplexing_ = false;
    panda_->set_safety_model(cereal::CarParams::SafetyModel::ELM327, 1U);
    initialized_ = true;
  }

  // Switch between multiplexing modes based on the OBD multiplexing request
  bool obd_multiplexing_requested = params_.getBool("ObdMultiplexingEnabled");
  if (obd_multiplexing_requested != prev_obd_multiplexing_) {
    const uint16_t safety_param = obd_multiplexing_requested ? 0U : 1U;
    panda_->set_safety_model(cereal::CarParams::SafetyModel::ELM327, safety_param);
    prev_obd_multiplexing_ = obd_multiplexing_requested;
    params_.putBool("ObdMultiplexingChanged", true);
  }
}

bool PandaSafety::pandaHasCarSafety() {
  // CarParams and ControlsReady are cleared when the manager starts and on each onroad transition: set only while this
  // drive's card runs, so a panda in that safety mode was set up by this drive
  if (!params_.getBool("ControlsReady")) {
    return false;
  }
  std::string params_string = params_.get("CarParams");
  auto health = panda_->get_state();
  if (params_string.empty() || !health) {
    return false;
  }
  AlignedBuffer aligned_buf;
  capnp::FlatArrayMessageReader cmsg(aligned_buf.align(params_string.data(), params_string.size()));
  cereal::CarParams::Reader car_params = cmsg.getRoot<cereal::CarParams>();
  auto safety_configs = car_params.getSafetyConfigs();
  if (safety_configs.size() == 0) {
    return false;
  }
  bool same = health->safety_mode_pkt == (uint8_t)safety_configs[0].getSafetyModel() &&
              health->safety_param_pkt == safety_configs[0].getSafetyParam() &&
              health->alternative_experience_pkt == car_params.getAlternativeExperience();
  if (same) {
    LOGW("s20: panda still in this drive's safety mode %d param %d, kept", (int)health->safety_mode_pkt, health->safety_param_pkt);
  }
  return same;
}

std::string PandaSafety::fetchCarParams() {
  if (!params_.getBool("FirmwareQueryDone")) {
    return {};
  }

  if (!log_once_) {
    LOGW("Finished FW query, Waiting for params to set safety model");
    log_once_ = true;
  }

  if (!params_.getBool("ControlsReady")) {
    return {};
  }
  return params_.get("CarParams");
}

void PandaSafety::setSafetyMode(const std::string &params_string) {
  AlignedBuffer aligned_buf;
  capnp::FlatArrayMessageReader cmsg(aligned_buf.align(params_string.data(), params_string.size()));
  cereal::CarParams::Reader car_params = cmsg.getRoot<cereal::CarParams>();

  auto safety_configs = car_params.getSafetyConfigs();
  uint16_t alternative_experience = car_params.getAlternativeExperience();

  cereal::CarParams::SafetyModel safety_model = safety_configs[0].getSafetyModel();
  uint16_t safety_param = safety_configs[0].getSafetyParam();

  LOGW("setting safety model: %d, param: %d, alternative experience: %d", (int)safety_model, safety_param, alternative_experience);
  panda_->set_alternative_experience(alternative_experience);
  panda_->set_safety_model(safety_model, safety_param);
}
