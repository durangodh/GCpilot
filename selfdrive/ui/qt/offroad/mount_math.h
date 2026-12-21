#pragma once

#include <algorithm>
#include <cmath>

// Settings → Mount angle (fitting a new mount): where the phone points, from its accelerometer, and openpilot's
// mount limits drawn on the road frame. No Qt here, so selfdrive/ui/tests/test_mount_math.py can check it against
// openpilot's camera model.
//
// The phone is in landscape with its rear camera looking forward (-z of the Android sensor frame: x right, y up in
// portrait, z out of the screen). A resting accelerometer reads +g on the axis that points up; the x or y axis that
// carries gravity is the picture's up. The camera frame is x right, y down, z forward. Angles use openpilot's
// calibration signs (settings/device.py): pitch > 0 = pointed down, yaw > 0 = pointed left; roll > 0 = right side lower.
namespace mount_math {

constexpr double DEG = 180.0 / M_PI;
// calibrationd's PITCH_LIMITS (not mici) and YAW_LIMITS: outside them openpilot does not calibrate
constexpr double PITCH_UP_MAX = 0.09074112085129739 * DEG;
constexpr double PITCH_DOWN_MAX = 0.17 * DEG;
constexpr double YAW_MAX = 0.06912048084718235 * DEG;
// the middle of the pitch range: the most room either way
constexpr double PITCH_MID = (PITCH_DOWN_MAX - PITCH_UP_MAX) / 2;

// World up in the camera frame as a unit vector, from the accelerometer (at rest it reads up); false when it is not
// about 1 g or the phone lies flat.
inline bool upInCamera(double gx, double gy, double gz, double u[3]) {
  const double n = std::sqrt(gx * gx + gy * gy + gz * gz);
  if (!(n > 4 && n < 16)) return false;
  double up[3] = {0, 0, 0};
  if (std::abs(gx) >= std::abs(gy)) up[0] = gx > 0 ? 1 : gx < 0 ? -1 : 0;
  else up[1] = gy > 0 ? 1 : -1;
  if (up[0] == 0 && up[1] == 0) return false;  // gravity along z: lying flat, not mounted
  const double fwd[3] = {0, 0, -1};
  const double right[3] = {fwd[1] * up[2] - fwd[2] * up[1], fwd[2] * up[0] - fwd[0] * up[2], fwd[0] * up[1] - fwd[1] * up[0]};
  const double g[3] = {gx / n, gy / n, gz / n};
  auto dot = [](const double *a, const double *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; };
  u[0] = dot(g, right);
  u[1] = -dot(g, up);
  u[2] = dot(g, fwd);
  return true;
}

// degrees, > 0 = pointed down (as openpilot's calibration)
inline double pitch(const double u[3]) { return -std::asin(std::clamp(u[2], -1.0, 1.0)) * DEG; }

// degrees, > 0 = the right side (seen from the driver's seat) lower
inline double roll(const double u[3]) { return std::atan2(-u[0], -u[1]) * DEG; }

inline bool pitchOk(double p) { return p > -PITCH_UP_MAX && p < PITCH_DOWN_MAX; }

// the horizon's y in the road frame at frame x, for a pinhole camera of focal length f at (cx, cy)
inline double horizonY(const double u[3], double x, double f, double cx, double cy) {
  return cy - f * (u[2] + u[0] * (x - cx) / f) / u[1];
}

// where the horizon is when the phone points this many degrees down (no roll)
inline double horizonYAtPitch(double p, double f, double cy) { return cy - f * std::tan(p / DEG); }

// where the car's straight-ahead direction is when the phone points this many degrees left
inline double aheadXAtYaw(double yaw, double f, double cx) { return cx + f * std::tan(yaw / DEG); }

}  // namespace mount_math
