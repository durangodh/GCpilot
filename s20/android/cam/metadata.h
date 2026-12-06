// A camera_metadata_t blob (the format the camera HAL takes and returns: AOSP system/media camera_metadata.c), read
// into entries, changed, and written back: the same as s20cam's hal/Metadata.java, byte for byte (tests/test_s20halcam.py
// compares the two). Layout (little endian): a 48-byte header, then 16-byte entries (tag, count, value or data offset,
// type), then the data area (8-byte aligned) holding every value larger than 4 bytes, each 8-byte aligned. Values of 4
// bytes or less sit in the entry itself. Entries keep the order they were first set in (Java's LinkedHashMap).
#pragma once

#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <utility>
#include <vector>

namespace s20 {

enum : uint8_t { TYPE_BYTE = 0, TYPE_INT32 = 1, TYPE_FLOAT = 2, TYPE_INT64 = 3, TYPE_DOUBLE = 4, TYPE_RATIONAL = 5 };

// tags (system/media camera_metadata_tags.h)
enum : uint32_t {
  CONTROL_AE_ANTIBANDING_MODE = 0x10000, CONTROL_AE_EXPOSURE_COMPENSATION = 0x10001, CONTROL_AE_MODE = 0x10003,
  CONTROL_AE_TARGET_FPS_RANGE = 0x10005, CONTROL_AF_MODE = 0x10007, CONTROL_AWB_MODE = 0x1000b,
  CONTROL_CAPTURE_INTENT = 0x1000d, CONTROL_MODE = 0x1000f, CONTROL_VIDEO_STABILIZATION_MODE = 0x10011,
  CONTROL_AE_COMPENSATION_RANGE = 0x10015, CONTROL_AE_COMPENSATION_STEP = 0x10016, EDGE_MODE = 0x30000,
  LENS_FOCUS_DISTANCE = 0x80003, LENS_OPTICAL_STABILIZATION_MODE = 0x80004, LENS_POSE_ROTATION = 0x80006,
  LENS_POSE_TRANSLATION = 0x80007, LENS_INTRINSIC_CALIBRATION = 0x8000a, LENS_INFO_AVAILABLE_FOCAL_LENGTHS = 0x90002,
  LENS_INFO_MINIMUM_FOCUS_DISTANCE = 0x90005, NOISE_REDUCTION_MODE = 0xa0000, REQUEST_PIPELINE_MAX_DEPTH = 0xc000a,
  REQUEST_PARTIAL_RESULT_COUNT = 0xc000b, SCALER_CROP_REGION = 0xd0000, SCALER_AVAILABLE_STREAM_CONFIGURATIONS = 0xd000a,
  SENSOR_EXPOSURE_TIME = 0xe0000, SENSOR_FRAME_DURATION = 0xe0001, SENSOR_SENSITIVITY = 0xe0002,
  SENSOR_TIMESTAMP = 0xe0010, SENSOR_INFO_ACTIVE_ARRAY_SIZE = 0xf0000, SENSOR_INFO_SENSITIVITY_RANGE = 0xf0001,
  SENSOR_INFO_EXPOSURE_TIME_RANGE = 0xf0003, SENSOR_INFO_PHYSICAL_SIZE = 0xf0005,
  STATISTICS_FACE_DETECT_MODE = 0x110000, INFO_SUPPORTED_BUFFER_MANAGEMENT_VERSION = 0x150002,
};

inline int type_size(uint8_t t) {
  static const int s[] = {1, 4, 4, 8, 8, 8};
  return t < 6 ? s[t] : 0;
}

struct MetaEntry {
  uint8_t type = 0;
  uint32_t count = 0;
  std::vector<uint8_t> data;  // count * type size bytes, little endian
  template <typename T> T at(uint32_t i) const {
    T v{};
    if ((i + 1) * sizeof(T) <= data.size()) memcpy(&v, data.data() + i * sizeof(T), sizeof(T));
    return v;
  }
  int32_t i32(uint32_t i) const { return at<int32_t>(i); }
  int64_t i64(uint32_t i) const { return at<int64_t>(i); }
  float f32(uint32_t i) const { return at<float>(i); }
  int u8(uint32_t i) const { return i < data.size() ? data[i] : 0; }
};

class Metadata {
 public:
  std::vector<std::pair<uint32_t, MetaEntry>> entries;
  int64_t vendor_id = -1;  // CAMERA_METADATA_INVALID_VENDOR_ID

  static uint32_t rd32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }
  static void wr32(uint8_t* p, uint32_t v) { memcpy(p, &v, 4); }

  static Metadata parse(const uint8_t* blob, size_t n) {
    Metadata m;
    if (!blob || n < HEADER) return m;
    uint32_t count = rd32(blob + 12), start = rd32(blob + 20), data_start = rd32(blob + 32);
    memcpy(&m.vendor_id, blob + 40, 8);
    for (uint32_t i = 0; i < count; i++) {
      size_t e = (size_t)start + (size_t)ENTRY * i;
      if (e + ENTRY > n) break;
      uint32_t tag = rd32(blob + e), cnt = rd32(blob + e + 4);
      uint8_t type = blob[e + 12];
      if (type >= 6) continue;
      size_t bytes = (size_t)cnt * type_size(type);
      const uint8_t* src = blob + e + 8;
      if (bytes > 4) {
        size_t off = (size_t)data_start + rd32(blob + e + 8);
        if (off + bytes > n) continue;
        src = blob + off;
      }
      MetaEntry me;
      me.type = type;
      me.count = cnt;
      me.data.assign(src, src + bytes);
      m.put(tag, std::move(me));
    }
    return m;
  }
  static Metadata parse(const std::vector<uint8_t>& b) { return parse(b.data(), b.size()); }

  const MetaEntry* get(uint32_t tag) const {
    for (auto& e : entries) if (e.first == tag) return &e.second;
    return nullptr;
  }

  Metadata& set(uint32_t tag, uint8_t type, std::vector<uint8_t> data) {
    MetaEntry me;
    me.type = type;
    me.count = data.size() / type_size(type);
    me.data = std::move(data);
    put(tag, std::move(me));
    return *this;
  }
  Metadata& set_byte(uint32_t tag, int v) { return set(tag, TYPE_BYTE, {(uint8_t)v}); }
  Metadata& set_int32(uint32_t tag, std::initializer_list<int32_t> v) {
    std::vector<uint8_t> d(4 * v.size());
    size_t i = 0;
    for (int32_t x : v) { memcpy(d.data() + 4 * i, &x, 4); i++; }
    return set(tag, TYPE_INT32, std::move(d));
  }
  Metadata& set_int64(uint32_t tag, int64_t v) {
    std::vector<uint8_t> d(8);
    memcpy(d.data(), &v, 8);
    return set(tag, TYPE_INT64, std::move(d));
  }
  Metadata& set_float(uint32_t tag, float v) {
    std::vector<uint8_t> d(4);
    memcpy(d.data(), &v, 4);
    return set(tag, TYPE_FLOAT, std::move(d));
  }

  std::vector<uint8_t> to_bytes() const {
    uint32_t n = entries.size(), data_bytes = 0;
    for (auto& e : entries) if (e.second.data.size() > 4) data_bytes += align(e.second.data.size());
    uint32_t data_start = align(HEADER + ENTRY * n), size = align(data_start + data_bytes);
    std::vector<uint8_t> b(size, 0);
    uint32_t h[] = {size, 1, 0, n, n, HEADER, data_bytes, data_bytes, data_start, 0};  // size, version, flags (not sorted), ...
    for (int i = 0; i < 10; i++) wr32(b.data() + 4 * i, h[i]);
    memcpy(b.data() + 40, &vendor_id, 8);
    uint32_t i = 0, off = 0;
    for (auto& e : entries) {
      uint8_t* p = b.data() + HEADER + ENTRY * i++;
      wr32(p, e.first);
      wr32(p + 4, e.second.count);
      const auto& d = e.second.data;
      if (d.size() <= 4) {
        if (!d.empty()) memcpy(p + 8, d.data(), d.size());
      } else {
        wr32(p + 8, off);
        memcpy(b.data() + data_start + off, d.data(), d.size());
        off += align(d.size());
      }
      p[12] = e.second.type;
    }
    return b;
  }

  // an empty, valid blob (session parameters with nothing in them)
  static std::vector<uint8_t> empty() { return Metadata().to_bytes(); }

 private:
  static constexpr uint32_t HEADER = 48, ENTRY = 16;
  static uint32_t align(size_t x) { return (uint32_t)((x + 7) / 8 * 8); }
  void put(uint32_t tag, MetaEntry e) {
    for (auto& x : entries) if (x.first == tag) { x.second = std::move(e); return; }
    entries.emplace_back(tag, std::move(e));
  }
};

}  // namespace s20
