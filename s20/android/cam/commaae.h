// Exposure like a comma camera's (s20cam's hal/CommaAe.java in C++, step for step; tests/test_s20halcam.py runs both
// on the same results). Two parts, both from the camera's own results (exposure time x ISO: the scene's light):
// - shutter priority: the exposure time a comma 3 (AR0231: 2..2133 lines of 18.75 us, DC gain 2.5x with hysteresis,
//   its target grey) would take in this scene, set through the Qualcomm HAL's exposure time priority (vendor tags
//   org.codeaurora.qcamera3.iso_exp_priority); the HAL's auto exposure then picks the ISO. Kept between min and max,
//   in whole periods of the lights' flicker (mains 60 Hz: 120 Hz) where the scene allows, shortened when the HAL is at
//   its lowest ISO, lengthened when its ISO runs out; changed only by more than 20 %, at most every 10 requests
// - exposure compensation from the scene: night 0..1 (scene light 0.004 .. 0.5 ISO-100 s, our compensation taken
//   back out, smoothed), -15 steps at full night (darker frames at night, like a comma camera's); or a fixed value
#pragma once

#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <map>
#include <string>

namespace s20 {

class CommaAe {
 public:
  static constexpr int FROM_SCENE = INT_MIN;

  // the comma camera model per S20 camera: road (0) and wide (2); another camera has no shutter priority
  struct Sensor {
    float k;         // scene light (ISO-100 s) -> comma exposure (lines x gain)
    float min_grey;  // darkest target grey
    int iso_limit;   // ISO the HAL's auto exposure stops at (0: 3/4 of the sensor's highest)
  };
  static bool sensor_for(const std::string& cam, Sensor* s) {
    if (cam == "0") { *s = {11337.0f, 0.1f, 0}; return true; }
    if (cam == "2") { *s = {12268.0f, 0.1f, 1328}; return true; }
    return false;
  }

  // camera.conf: shutter_priority, min_exposure_us, max_exposure_us, flicker_hz, ae_compensation
  struct Config {
    bool shutter = true;
    int64_t min_ns = 1000000;      // 1 ms
    int64_t max_ns = 40000000;     // 40 ms
    int64_t flicker_ns = 8333333;  // 120 Hz
    int comp_fixed = FROM_SCENE;
  };
  // each key as strtol reads it (a leading number), checked as the HAL bridge always did; a bad value: the default
  static Config config(const std::map<std::string, std::string>& o) {
    Config c;
    long v;
    bool ok = number(o, "shutter_priority", &v);
    c.shutter = ok && (unsigned long)v < 2 ? v == 1 : true;
    ok = number(o, "min_exposure_us", &v);
    c.min_ns = (ok && (unsigned long)v < 50001 ? v : 1000) * 1000LL;
    ok = number(o, "max_exposure_us", &v);
    c.max_ns = (ok && (unsigned long)v < 50001 ? v : 40000) * 1000LL;
    ok = number(o, "flicker_hz", &v);
    unsigned hz = ok && (unsigned long)v < 1001 ? (unsigned)v : 120;
    c.flicker_ns = hz ? 1000000000u / hz : 0;
    ok = number(o, "ae_compensation", &v);
    c.comp_fixed = ok && v >= -24 && v <= 24 ? (int)v : FROM_SCENE;
    return c;
  }
  static bool number(const std::map<std::string, std::string>& o, const char* key, long* v) {
    auto it = o.find(key);
    if (it == o.end()) return false;
    const char* s = it->second.c_str();
    char* end = nullptr;
    errno = 0;
    *v = strtol(s, &end, 10);
    return end != s && errno == 0;
  }

  // sensor: null for a camera without the model; iso range, shortest exposure (ns) and compensation step (EV) from
  // the camera's characteristics (0: not given, the usual values instead)
  CommaAe(const Sensor* sensor, const Config& c, int iso_min, int iso_max, int64_t sensor_min_ns, float comp_step)
      : has_sensor_(sensor != nullptr), cfg_(c) {
    if (sensor) sensor_ = *sensor;
    if (iso_min > 0 || iso_max > 0) { iso_min_ = iso_min; iso_max_ = iso_max; }
    if (sensor_min_ns > 0) sensor_min_ns_ = sensor_min_ns;
    if (comp_step > 0) step_ = comp_step;
    shutter_on_ = cfg_.shutter && cfg_.max_ns >= 1 && has_sensor_;
  }

  bool shutter_on() const { return shutter_on_; }
  void no_shutter() { shutter_on_ = false; }  // the HAL has no exposure time priority
  const Config& config() const { return cfg_; }
  int start_compensation() const { return cfg_.comp_fixed == FROM_SCENE ? 0 : cfg_.comp_fixed; }

  // a result's exposure time (ns) and ISO
  void result(int64_t exp_ns, int iso) {
    if (exp_ns < 1 || iso < 1) return;
    last_exp_ = exp_ns;
    last_iso_ = iso;
    float scene = (float)exp_ns * 0x1.12e0bep-30f * (float)iso / 100.0f;  // ISO-100 seconds
    // night from the scene light without our compensation
    float n = (std::log(scene * std::exp2(step_ * (float)(-applied_comp_))) + 0x1.615f9ep+2f) / 0x1.350318p+2f;
    float n1 = n > 1.0f ? 1.0f : n;
    n = n < 0.0f ? 0.0f : n1;
    night_ = night_ < 0.0f ? n : night_ + (n - night_) * 0x1.99999ap-6f;  // 0.025
    desired_comp_ = cfg_.comp_fixed == FROM_SCENE ? (int)std::llround((double)(night_ * -15.0f)) : cfg_.comp_fixed;
    if (shutter_on_) shutter_target(exp_ns, iso, scene);
  }

  struct Change {
    bool shutter = false, compensation = false, log = false;
    int64_t shutter_ns = 0, was_ns = 0;
    int compensation_value = 0;
  };
  // before each request (its frame number): what to send with it
  Change request(uint32_t fn) {
    Change c;
    if (shutter_on_ && pending_ >= 1 && fn - last_change_fn_ >= (longer_ ? 5u : 10u)) {
      bool apply = false;
      if (applied_ < 1) {
        apply = c.log = true;
      } else if ((float)pending_ * 0x1.333334p+0f < (float)applied_ || (float)applied_ * 0x1.333334p+0f < (float)pending_) {
        apply = true;  // more than 20 % away
        c.log = fn - last_log_fn_ >= 100;
      }
      if (apply) {
        if (c.log) last_log_fn_ = fn;
        c.was_ns = applied_;
        last_change_fn_ = fn;
        applied_ = pending_;
        c.shutter = true;
        c.shutter_ns = applied_;
      }
    }
    c.compensation_value = desired_comp_;
    if (desired_comp_ != applied_comp_ && (fn - last_comp_fn_ >= 10 || c.shutter)) {
      applied_comp_ = desired_comp_;
      last_comp_fn_ = fn;
      c.compensation = true;
    }
    c.compensation |= c.shutter;  // sent along with every shutter change
    return c;
  }

  double night() const { return night_ < 0.0f ? 0.0 : night_; }
  float grey() const { return grey_; }
  int compensation() const { return applied_comp_; }
  int desired_compensation() const { return desired_comp_; }
  int64_t shutter_ns() const { return applied_; }
  int64_t pending_ns() const { return pending_; }
  int64_t last_exposure_ns() const { return last_exp_; }
  int last_iso() const { return last_iso_; }

 private:
  // the shutter time a comma camera would take for this scene -> pending_
  void shutter_target(int64_t exp_ns, int iso, float scene) {
    float g = std::log2(scene * sensor_.k + 1.0f) * -0x1.333334p-2f / 0x1.919fb8p+3f + 0x1.99999ap-2f;  // target grey
    float g1 = g > 0x1.99999ap-2f ? 0x1.99999ap-2f : g;
    g = g < sensor_.min_grey ? sensor_.min_grey : g1;
    if (grey_ > 0.0f) g = grey_ + (g - grey_) * 0x1.460cbcp-8f;  // 1/201
    grey_ = g;
    double gain;  // the comma camera's gain: DC gain on in the dark, off again above 0.3
    if (dc_) {
      if (g > 0x1.333334p-2f) { dc_ = false; gain = 0x1.99999ap-1; } else gain = 2.0;
    } else {
      if (g < 0x1.99999ap-3f) { dc_ = true; gain = 2.0; } else gain = 0x1.99999ap-1;
    }
    double lines = (double)(scene * sensor_.k) / gain;
    double t = lines < 2.0 ? 0x1.3a9f38bfea2f7p-15 : (lines > 2133.0 ? 2133.0 : lines) * 0x1.3a9f38bfea2f7p-16;  // s
    int64_t prev = applied_;
    bool at_min = false, more = false;
    float iso_lo = (float)iso_min_;
    if (prev > 0) {
      bool held = (uint64_t)std::llabs(exp_ns - prev) < (uint64_t)prev / 20;  // the HAL took our time
      at_min = iso_lo * 0x1.0ccccc0p+0f >= (float)iso && held;
      if (at_min) {
        double d = (double)prev * 1e-9 * 0x1.6666660p-1;  // 0.7
        if (d < t) t = d;
      }
      if (at_min || held) {
        double f;
        if (sensor_.iso_limit > 0) {
          more = !((float)(unsigned)sensor_.iso_limit * 0x1.f0a3d8p-1f > (float)iso);  // 0.97
          f = 2.0;
        } else {
          more = !((float)iso_max_ * 0.75f > (float)iso);
          f = 4.0;
        }
        if (more) {
          double d = (double)prev * 1e-9 * f;
          if (t < d) t = d;
        }
      }
    }
    int64_t lo_ns = cfg_.min_ns > sensor_min_ns_ ? cfg_.min_ns : sensor_min_ns_;
    double hi = (double)cfg_.max_ns * 1e-9, lo = (double)lo_ns * 1e-9;
    if (hi < lo) lo = hi;
    t = t < lo ? lo : (hi < t ? hi : t);
    if (cfg_.flicker_ns >= 1) {
      double p = (double)cfg_.flicker_ns * 1e-9;
      double n_prev = std::round((double)prev * 1e-9 / p);
      bool off_grid = true;
      float margin = 1.5f;
      if (n_prev >= 1.0) {
        off_grid = std::fabs((double)prev * 1e-9 - p * n_prev) >= p * 0.02;
        margin = off_grid ? 1.5f : 0x1.19999ap+0f;  // 1.1
      }
      bool whole = true;  // whole flicker periods
      if (t < p) {
        // shorter than one period: one period only when the HAL can reach it at a low enough ISO
        whole = !(p > hi) && !((double)exp_ns * (double)iso * 1e-9 / p < (double)(iso_lo * margin));
      }
      if (whole) {
        double n = t / p, r = std::round(n);
        if (!(at_min || off_grid || more) && std::fabs(n - n_prev) < 0.75) r = n_prev;
        double max_n = std::floor(hi / p);
        double r1 = max_n < r ? max_n : r;
        t = p * (r < 1.0 ? 1.0 : r1);
      }
    }
    pending_ = std::llround(t * 1e9);
    longer_ = pending_ > prev && more;
  }

  bool has_sensor_;
  Sensor sensor_ = {0, 0, 0};
  Config cfg_;
  int iso_min_ = 50, iso_max_ = 3200;
  int64_t sensor_min_ns_ = 100000;
  float step_ = 0x1.99999ap-4f;  // 0.1 EV
  bool shutter_on_;

  float night_ = 0.0f, grey_ = 0.0f;
  bool dc_ = false, longer_ = false;
  int desired_comp_ = 0, applied_comp_ = 0;
  int64_t pending_ = 0, applied_ = 0, last_exp_ = 0;
  int last_iso_ = 0;
  uint32_t last_change_fn_ = 0, last_log_fn_ = 0, last_comp_fn_ = 0;
};

}  // namespace s20
