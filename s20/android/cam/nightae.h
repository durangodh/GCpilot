// Day and night for a road camera from its own exposure results: s20cam's hal/NightAe.java in C++, step for step
// (tests/test_s20halcam.py runs both on the same results). Night 0 (day) .. 1 (night) from how much light the scene
// gives (exposure time x sensitivity, our exposure compensation taken back out), smoothed. At night the exposure goes
// down by NIGHT_EV (shorter frames, less blur) and the ISP noise reduction goes off (it smears faint lane lines).
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace s20 {

class NightAe {
 public:
  // scene light in ISO-100 seconds (exposure s * ISO / 100 at no compensation): full day ~0.0005, dusk 0.02, a lit
  // street at night ~0.3
  static constexpr double DUSK = 0.02, DARK = 0.15;
  static constexpr double NIGHT_EV = -1.0;  // exposure compensation at full night
  static constexpr double SMOOTH = 0.05;    // per result (20 a second: ~1 s)
  static constexpr int MIN_RESULTS = 40;    // results between two compensation changes (~2 s: the AE settles)

  // compensation range and step (android.control.aeCompensationRange / Step); step_ev 0: no compensation
  NightAe(int comp_min, int comp_max, double step_ev) : comp_min_(comp_min), comp_max_(comp_max), step_ev_(step_ev) {}

  // a result's exposure time (ns) and sensitivity (ISO); true when the settings should change
  bool update(int64_t exposure_ns, int iso) {
    if (exposure_ns <= 0 || iso <= 0) return false;
    double scene = exposure_ns / 1e9 * iso / 100.0 * std::pow(2.0, -comp_ * step_ev_);
    double n = (std::log(scene) - std::log(DUSK)) / (std::log(DARK) - std::log(DUSK));
    n = std::max(0.0, std::min(1.0, n));
    night_ = night_ < 0 ? n : night_ + (n - night_) * SMOOTH;
    since_change_++;
    bool changed = false;
    if (step_ev_ > 0 && since_change_ >= MIN_RESULTS) {
      int want = (int)java_round(NIGHT_EV * night_ / step_ev_);
      want = std::max(comp_min_, std::min(comp_max_, want));
      if (want != comp_) { comp_ = want; since_change_ = 0; changed = true; }
    }
    bool off = nr_off_ ? night_ > 0.4 : night_ > 0.6;
    if (off != nr_off_) { nr_off_ = off; changed = true; }
    return changed;
  }

  double night() const { return std::max(0.0, night_); }
  int compensation() const { return comp_; }
  double compensation_ev() const { return comp_ * step_ev_; }
  bool noise_reduction_off() const { return nr_off_; }

  // Java's Math.round: halves up (-2.5 -> -2), not away from zero like lround
  static int64_t java_round(double x) { return (int64_t)std::floor(x + 0.5); }

 private:
  int comp_min_, comp_max_;
  double step_ev_;
  double night_ = -1;  // -1: no result yet
  int comp_ = 0, since_change_ = MIN_RESULTS;
  bool nr_off_ = false;
};

}  // namespace s20
