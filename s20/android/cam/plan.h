// Make an S20 camera look like a comma camera: s20cam's Plan.java in C++, the same float arithmetic in the same order
// (built with -ffp-contract=off; tests/test_s20halcam.py runs both on the same cameras and compares every number).
// Frames of out_w x out_h whose focal length is `focal` px with the optical center at (tcx, tcy), so openpilot's camera
// config and compiled warps apply unchanged. A sensor crop (digital zoom) narrows the field of view when the lens is
// wider than wanted; when it is narrower, the whole sensor is scaled down and the frame gets a black border. A capture
// larger than the frame (4:3 for comma's 1928x1208) has its part around the optical center (cut) go into the frame.
// The camera's numbers come from the HAL's static metadata here (Java: the camera service's CameraCharacteristics).
#pragma once

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <string>
#include <utility>
#include <vector>

#include "metadata.h"

namespace s20 {

// Java's Math.round(float): floor(x + 1/2), exact in double for a float
inline int jround(float x) { return (int)std::floor((double)x + 0.5); }

struct CamInfo {
  int act_left = 0, act_top = 0, act_w = 0, act_h = 0;  // active array
  float fx = 0, cx = 0, cy = 0;                         // in active-array pixels
  std::vector<std::pair<int, int>> sizes;               // YUV_420_888 output sizes, in the HAL's order
};

struct Plan {
  bool ok = false;
  std::string id, error;
  int cap_w = 0, cap_h = 0, out_w = 0, out_h = 0, off_x = 0, off_y = 0;
  int cut_x = 0, cut_y = 0, cut_w = 0, cut_h = 0;  // the part of the capture that goes into the frame
  int crop_l = 0, crop_t = 0, crop_r = 0, crop_b = 0;
  float focal = 0;  // actual focal length of the output frame

  std::string str() const {
    char cut[96] = "", b[400];
    if (cut_w < cap_w || cut_h < cap_h) snprintf(cut, sizeof(cut), " (its %dx%d at %d,%d)", cut_w, cut_h, cut_x, cut_y);
    snprintf(b, sizeof(b), "camera %s: capture %dx%d of sensor [%d,%d][%d,%d]%s -> %dx%d frame at (%d,%d), focal %.1f px",
             id.c_str(), cap_w, cap_h, crop_l, crop_t, crop_r, crop_b, cut, out_w, out_h, off_x, off_y, focal);
    return b;
  }
};

// fx_scale: the HAL's real focal length over the calibration's (1 when it matches)
inline Plan make_plan(const std::string& id, const CamInfo& c, int out_w, int out_h, float want_focal, float fx_scale,
                      float tcx, float tcy) {
  Plan p;
  p.id = id;
  float fx = c.fx * fx_scale, cx = c.cx, cy = c.cy;
  // sensor pixels per output pixel that gives the wanted focal length; capture as much of the frame as fits
  float scale = fx / want_focal;
  int best_w = -1, best_h = -1;
  float best_cover = -1;
  for (auto& s : c.sizes) {
    int sw = s.first, sh = s.second;
    // up to twice the frame: a larger (4:3) capture is cut to the frame instead of leaving bands
    if (sw > 2 * out_w || sh > 2 * out_h || sw % 2 != 0 || sh % 2 != 0) continue;
    float crop_w = sw * scale, crop_h = sh * scale;
    float fit = std::fmin(1.f, std::fmin(c.act_w / crop_w, c.act_h / crop_h));  // <1: sensor too small, must shrink
    // the part of the frame it fills (exact focal first), then the smaller capture
    float filled = std::fmin(sw * fit, (float)out_w) * std::fmin(sh * fit, (float)out_h);
    float cover = filled - std::fabs(fit - 1.f) * 1e5f - sw * (float)sh * 1e-4f;
    if (cover > best_cover) { best_cover = cover; best_w = sw; best_h = sh; }
  }
  if (best_w < 0) {
    char e[160];
    snprintf(e, sizeof(e), "camera %s: no YUV size fits %dx%d", id.c_str(), out_w, out_h);
    p.error = e;
    return p;
  }
  float crop_w = best_w * scale, crop_h = best_h * scale;
  float fit = std::fmin(1.f, std::fmin(c.act_w / crop_w, c.act_h / crop_h));
  crop_w *= fit;
  crop_h *= fit;
  // center the crop on the optical center, kept inside the sensor
  int x0 = jround(std::fmax(0.f, std::fmin(c.act_w - crop_w, cx - crop_w / 2)));
  int y0 = jround(std::fmax(0.f, std::fmin(c.act_h - crop_h, cy - crop_h / 2)));
  p.crop_l = c.act_left + x0;
  p.crop_t = c.act_top + y0;
  p.crop_r = c.act_left + x0 + jround(crop_w);
  p.crop_b = c.act_top + y0 + jround(crop_h);
  float out_per_sensor = best_w / crop_w;
  p.focal = fx * out_per_sensor;
  // place the image so the optical center lands at (tcx, tcy)
  float ocx = (cx - x0) * out_per_sensor, ocy = (cy - y0) * out_per_sensor;
  p.cap_w = best_w;
  p.cap_h = best_h;
  p.out_w = out_w;
  p.out_h = out_h;
  // the part of the capture in the frame: all of it, or the frame's size around the optical center (even offsets)
  p.cut_w = std::min(p.cap_w, out_w) & ~1;
  p.cut_h = std::min(p.cap_h, out_h) & ~1;
  p.cut_x = std::max(0, std::min(p.cap_w - p.cut_w, jround(ocx - tcx))) & ~1;
  p.cut_y = std::max(0, std::min(p.cap_h - p.cut_h, jround(ocy - tcy))) & ~1;
  float ocx_cut = ocx - p.cut_x, ocy_cut = ocy - p.cut_y;
  // even, like the cut: the chroma's U,V pairs and rows stay whole
  p.off_x = std::max(0, std::min(out_w - p.cut_w, jround(tcx - ocx_cut))) & ~1;
  p.off_y = std::max(0, std::min(out_h - p.cut_h, jround(tcy - ocy_cut))) & ~1;
  p.ok = true;
  return p;
}

// the camera's numbers from its static metadata (ICameraDevice.getCameraCharacteristics), as the camera service gives
// them to Java: the calibration when there is one, else from the lens and sensor size; YUV_420_888 (0x23) output
// sizes, without the slow high-resolution ones when the camera lists them apart (BURST_CAPTURE: over 50 ms a frame)
inline bool cam_info(const Metadata& m, CamInfo* c, std::string* error) {
  const MetaEntry* act = m.get(SENSOR_INFO_ACTIVE_ARRAY_SIZE);
  if (!act || act->count < 4) { *error = "no active array size"; return false; }
  c->act_left = act->i32(0); c->act_top = act->i32(1); c->act_w = act->i32(2); c->act_h = act->i32(3);
  const MetaEntry* k = m.get(LENS_INTRINSIC_CALIBRATION);  // fx, fy, cx, cy, s in active-array pixels
  bool hk = k && k->count >= 5;
  if (hk && k->f32(0) > 0) {
    c->fx = k->f32(0);
  } else {
    const MetaEntry* f = m.get(LENS_INFO_AVAILABLE_FOCAL_LENGTHS);
    const MetaEntry* ps = m.get(SENSOR_INFO_PHYSICAL_SIZE);
    if (!f || !ps || f->count < 1 || ps->count < 2) { *error = "no calibration, focal length or sensor size"; return false; }
    c->fx = f->f32(0) / ps->f32(0) * c->act_w;
  }
  c->cx = hk && k->f32(2) > 0 ? k->f32(2) : c->act_w / 2.f;
  c->cy = hk && k->f32(3) > 0 ? k->f32(3) : c->act_h / 2.f;

  bool burst = false;
  if (const MetaEntry* caps = m.get(0xc000c)) {  // REQUEST_AVAILABLE_CAPABILITIES
    for (uint32_t i = 0; i < caps->count; i++) burst |= caps->u8(i) == 6;  // BURST_CAPTURE
  }
  const MetaEntry* durs = m.get(0xd000b);  // SCALER_AVAILABLE_MIN_FRAME_DURATIONS: (format, w, h, ns) int64
  const MetaEntry* sc = m.get(SCALER_AVAILABLE_STREAM_CONFIGURATIONS);  // (format, w, h, input) int32
  if (!sc) { *error = "no stream configurations"; return false; }
  for (uint32_t i = 0; i + 3 < sc->count; i += 4) {
    if (sc->i32(i) != 0x23 || sc->i32(i + 3) != 0) continue;  // YCbCr_420_888, OUTPUT
    int w = sc->i32(i + 1), h = sc->i32(i + 2);
    if (burst && durs) {
      int64_t d = 0;
      for (uint32_t j = 0; j + 3 < durs->count; j += 4)
        if (durs->i64(j) == 0x23 && durs->i64(j + 1) == w && durs->i64(j + 2) == h) { d = durs->i64(j + 3); break; }
      if (d > 50000000LL) continue;
    }
    c->sizes.emplace_back(w, h);
  }
  if (c->sizes.empty()) { *error = "no YUV output sizes"; return false; }
  return true;
}

}  // namespace s20
