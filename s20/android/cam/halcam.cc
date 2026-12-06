// s20halcam: the road and wide cameras straight from the camera HAL, a native program (Android NDK, binder NDK) in
// place of the Java bridge (s20cam halauto: HalAuto.java, hal/HalCam.java), doing the same: no camera service, one
// road and one wide request every 50 ms sent together (the HAL makes only the frames the model gets), gralloc buffers
// handed to the chroot as dma-bufs on the same sockets with the same messages, so s20camerad and the preview read it as
// before. No Java runtime between the HAL and the chroot (garbage collection pauses, ~6 s start). autostart.sh falls
// back to the Java bridge when this one cannot start or gets no frames.
//
//   s20halcam [road=0] [wide=2] [roadf=2648] [roadfx=1] [widef=608] [widec=974,599] [isp=1] [out=1928x1208]
//
// The same keys can be set in /data/s20pilot/share/camera.conf (key=value lines), read at each start; the command line
// wins. Placement in the comma-like frame: plan.h (Plan.java). ISP: edge enhancement off (edge=0..3), and exposure:
//   ae=comma (the default): like a comma camera's (commaae.h, hal/CommaAe.java): the exposure time a comma camera would
//     take, set as the HAL's exposure time priority, and darker frames at night (exposure compensation from the scene);
//     noise reduction noise_reduction=0..4 (0 off); shutter_priority=0|1, min_exposure_us, max_exposure_us,
//     flicker_hz (0: none), ae_compensation=-24..24 (a fixed compensation in place of the scene's)
//   ae=night: the earlier day/night compensation and noise reduction (nightae.h, hal/NightAe.java)
// isp=0: as the HAL sets it.
//
// Socket "@s20cam-hal-<cam>" (abstract unix, little endian), to the client, 64 bytes per frame:
//   0 'S20F'  4 type (1 frame)  8 buffer index  12 fd attached (bit 0: first time for this buffer; bits 8-30 ISO)
//  16 width  20 height  24 stride  28 scanlines (rows before the chroma)  32 gralloc format  36 buffer size
//  40 int64 frame number  48 int64 sensor timestamp (ns, CLOCK_BOOTTIME)  56 int32 uv offset
//  60 exposure: bits 0-19 exposure time (us), 20-29 night (0 day .. 1000); 0 when not known yet
// once on connecting, type 2: out w, h, cut x, y, w, h, frame offset x, y, float focal, nv21, camera
// back from the client, 8 bytes: 'S20R', buffer index (done with it).
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <deque>
#include <fstream>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <aidl/android/hardware/camera/device/BnCameraDeviceCallback.h>
#include <aidl/android/hardware/camera/device/ICameraDevice.h>
#include <aidl/android/hardware/camera/device/ICameraDeviceSession.h>
#include <aidl/android/hardware/camera/provider/ICameraProvider.h>
#include <android/hardware_buffer.h>

#include "commaae.h"
#include "metadata.h"
#include "nightae.h"
#include "plan.h"
#include "shim.h"

using namespace aidl::android::hardware::camera::device;
using aidl::android::hardware::camera::provider::ICameraProvider;
using aidl::android::hardware::common::NativeHandle;
using aidl::android::hardware::graphics::common::BufferUsage;
using aidl::android::hardware::graphics::common::Dataspace;
using aidl::android::hardware::graphics::common::PixelFormat;
namespace meta = aidl::android::hardware::camera::metadata;

namespace s20 {

static const char* PROVIDER = "android.hardware.camera.provider.ICameraProvider/internal/0";
static const char* CONF_FILE = "/data/s20pilot/share/camera.conf";
static const char* FOCUS_FILE = "/data/s20pilot/share/focus.txt";
static const uint32_t MAGIC_FRAME = 0x46303253, MAGIC_RELEASE = 0x52303253;  // "S20F", "S20R"
static const uint64_t USAGE_CPU_READ_OFTEN = 0x3;
static const int32_t DATASPACE_JFIF = 0x8c20000;  // HAL_DATASPACE_V0_JFIF, what the camera service gives YUV streams
static const int QCOM_MAGIC = 0x676d736d;         // 'gmsm': Qualcomm gralloc private_handle_t

static std::mutex g_log_mu;
static void logf(bool warn, const char* fmt, ...) {
  char b[1024];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  std::lock_guard<std::mutex> l(g_log_mu);
  printf("[s20halcam] %s%s\n", warn ? "WARN " : "", b);
  fflush(stdout);
}
#define LOGI(...) logf(false, __VA_ARGS__)
#define LOGW(...) logf(true, __VA_ARGS__)

static int64_t now_ms() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static std::string status_str(const ndk::ScopedAStatus& s) { return s.getDescription(); }

// where the capture goes in the comma-like frame (plan.h), sent to the client when it connects
struct Geometry {
  int out_w = 0, out_h = 0, cut_x = 0, cut_y = 0, cut_w = 0, cut_h = 0, off_x = 0, off_y = 0;
  float focal = 0;
  int crop_x = 0, crop_y = 0, crop_w = 0, crop_h = 0;  // the sensor crop for that focal length; none when crop_w is 0
};

// a camera output buffer from the phone's gralloc (like the camera service allocates for an ImageReader) and its native
// handle: what the HAL writes into, and the dma-buf (its first fd) the chroot maps without a copy
struct Buf {
  AHardwareBuffer* hb = nullptr;
  const native_handle_t* nh = nullptr;
  std::vector<int> ints;
  int width = 0, height = 0, stride = 0, format = 0, scanlines = 0, size = 0;
  uint64_t usage = 0;

  int fd0() const { return nh && nh->numFds > 0 ? nh->data[0] : -1; }

  // the handle for the HAL: its own copies of the fds go over binder
  NativeHandle handle() const {
    NativeHandle h;
    for (int i = 0; i < nh->numFds; i++) h.fds.emplace_back(fcntl(nh->data[i], F_DUPFD_CLOEXEC, 0));
    h.ints = ints;
    return h;
  }

  std::string describe() const {
    char b[512];
    int n = snprintf(b, sizeof(b), "%dx%d stride %d format %#x usage %#llx, %d fds, %zu ints, scanlines %d, size %d, ints:", width, height,
                     stride, format, (unsigned long long)usage, nh ? nh->numFds : 0, ints.size(), scanlines, size);
    for (size_t i = 0; i < std::min<size_t>(ints.size(), 20) && n < (int)sizeof(b) - 16; i++) n += snprintf(b + n, sizeof(b) - n, " %d", ints[i]);
    return b;
  }

  static bool allocate(int w, int h, int format, uint64_t usage, Buf* b, std::string* err) {
    AHardwareBuffer_Desc d = {};
    d.width = w;
    d.height = h;
    d.layers = 1;
    d.format = format;
    d.usage = usage;
    int r = AHardwareBuffer_allocate(&d, &b->hb);
    if (r != 0 || !b->hb) { *err = "gralloc could not allocate " + std::to_string(w) + "x" + std::to_string(h) + " format " + std::to_string(format) + " (" + std::to_string(r) + ")"; return false; }
    AHardwareBuffer_describe(b->hb, &d);
    b->nh = buffer_handle(b->hb);
    if (!b->nh || b->nh->numFds < 1) { *err = std::string("no native handle for the buffer (") + shim_error() + ")"; return false; }
    b->width = d.width;
    b->height = d.height;
    b->stride = d.stride;
    b->format = d.format;
    b->usage = d.usage;
    b->ints.assign(b->nh->data + b->nh->numFds, b->nh->data + b->nh->numFds + b->nh->numInts);
    if (b->ints.size() > 13 && b->ints[0] == QCOM_MAGIC) {  // magic, flags, width, height (aligned), ..., size at [13]
      b->scanlines = b->ints[3];
      b->size = b->ints[13];
    } else {
      b->scanlines = b->height;
      off_t end = lseek(b->fd0(), 0, SEEK_END);
      b->size = end > 0 ? (int)end : 0;
    }
    return true;
  }
};

static NativeHandle empty_handle() { return NativeHandle(); }

// wait for a release fence (a sync file: readable once the HAL's write is done); its fd (a ScopedFileDescriptor) is
// closed with the result
static void wait_fence(const NativeHandle& h) {
  for (auto& f : h.fds) {
    if (f.get() < 0) continue;
    pollfd p = {f.get(), POLLIN, 0};
    poll(&p, 1, 1000);
  }
}

static std::shared_ptr<ICameraProvider> provider() {
  static std::shared_ptr<ICameraProvider> p;
  if (!p) {
    AIBinder* b = wait_for_service(PROVIDER);
    if (b) p = ICameraProvider::fromBinder(ndk::SpAIBinder(b));
  }
  return p;
}

// the HAL's name for camera `cam` (".../0"), "" if it has none
static std::string device_name(const std::string& cam) {
  std::vector<std::string> ids;
  auto st = provider()->getCameraIdList(&ids);
  if (!st.isOk()) { LOGW("hal: camera list: %s", status_str(st).c_str()); return ""; }
  std::string name;
  for (auto& id : ids) {
    size_t s = id.rfind('/');
    if (s != std::string::npos && id.substr(s + 1) == cam) name = id;
  }
  return name;
}

// the Qualcomm HAL's exposure time priority (vendor tags org.codeaurora.qcamera3.iso_exp_priority: select_priority
// int32, 1 = exposure time; use_iso_exp_priority int64, the time in ns): false when the HAL has none
static bool exposure_priority_tags(uint32_t* select, uint32_t* time) {
  static int found = -1;
  static uint32_t sel = 0, tim = 0;
  if (found < 0) {
    found = 0;
    std::vector<aidl::android::hardware::camera::common::VendorTagSection> sections;
    auto st = provider()->getVendorTags(&sections);
    if (!st.isOk()) LOGW("hal: vendor tags: %s", status_str(st).c_str());
    size_t n = 0;
    int sel_type = -1, tim_type = -1;
    for (auto& sec : sections) {
      n += sec.tags.size();
      if (sec.sectionName != "org.codeaurora.qcamera3.iso_exp_priority") continue;
      for (auto& t : sec.tags) {
        if (t.tagName == "select_priority") { sel = (uint32_t)t.tagId; sel_type = (int)t.tagType; }
        if (t.tagName == "use_iso_exp_priority") { tim = (uint32_t)t.tagId; tim_type = (int)t.tagType; }
      }
    }
    found = sel_type == TYPE_INT32 && tim_type == TYPE_INT64;
    LOGI("hal: %zu vendor tags, exposure time priority tags %#x %#x (types %d %d)", n, sel, tim, sel_type, tim_type);
  }
  *select = sel;
  *time = tim;
  return found == 1;
}

// While openpilot's camera client is connected (s20camerad: openpilot onroad) the phone does not suspend: a kernel wake
// lock per camera with a 30 s timeout, written again every 10 s while the client is there (released when it leaves,
// and gone by itself 30 s after this program stops)
static void wake_lock(const std::string& name, bool hold) {
  std::string s = hold ? name + " 30000000000" : name;
  int fd = ::open(hold ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", O_WRONLY | O_CLOEXEC);
  bool ok = fd >= 0 && write(fd, s.data(), s.size()) == (ssize_t)s.size();
  int err = errno;
  if (fd >= 0) ::close(fd);
  static std::atomic<bool> warned{false};
  if (!ok && hold && !warned.exchange(true)) LOGW("hal: wake lock %s: %s", name.c_str(), strerror(err));
}

// the screen on, as the power key would, when openpilot's camera client comes (the car has started); at most every 5 s
static void wake_screen() {
  static std::atomic<int64_t> last{INT64_MIN / 2};
  int64_t now = now_ms();
  if (now - last.load() < 5000) return;
  last = now;
  std::thread([] {
    pid_t pid;
    const char* argv[] = {"input", "keyevent", "KEYCODE_WAKEUP", nullptr};
    if (posix_spawn(&pid, "/system/bin/input", nullptr, nullptr, (char* const*)argv, environ) == 0) waitpid(pid, nullptr, 0);
  }).detach();
}

class HalCam {
 public:
  HalCam(std::string cam, int w, int h, Geometry g, bool tune, std::map<std::string, std::string> conf)
      : cam_(std::move(cam)), width_(w), height_(h), geo_(g), tune_(tune), conf_(std::move(conf)), sock_name_("s20cam-hal-" + cam_),
        wake_name_("s20cam-" + cam_) {}

  // the HAL session, buffers and settings, and the socket for the client
  bool open(std::shared_ptr<ICameraDevice> dev, const Metadata& ch, const std::string& name);
  // one request now if a buffer is free (every 50 ms for each camera); false if none was or the HAL refused it
  bool submit_next(bool* failed);
  void set_focus(const std::string& want);
  std::string stats();
  void close();
  void keep_awake() { std::lock_guard<std::mutex> l(mu_); if (client_) wake_lock(wake_name_, true); }  // every 10 s
  int64_t results_total() { std::lock_guard<std::mutex> l(mu_); return results_total_; }

  // the HAL's callbacks (binder threads)
  void on_notify(const std::vector<NotifyMsg>& msgs);
  void on_results(const std::vector<CaptureResult>& results);
  void on_returned(const std::vector<StreamBuffer>& buffers);

 private:
  struct Client {
    int fd;
  };

  bool submit(int b);
  void exposure(int64_t exp_ns, int sens);
  void comma_request_locked(int fn);
  void deliver(int b, int fn, int64_t ts);
  int exposure_word();
  void release(int b);
  void drop_client_locked(const std::shared_ptr<Client>& which);
  void serve();
  void read_releases(std::shared_ptr<Client> c);
  bool send_all(int fd, const void* data, size_t n, int pass_fd);

  const std::string cam_;
  const int width_, height_, fmt_ = 0x23, nbuf_wanted_ = 8;
  const Geometry geo_;
  const bool tune_;
  const std::map<std::string, std::string> conf_;  // camera.conf and the command line
  const std::string sock_name_;
  const std::string wake_name_;  // the wake lock while a client is connected
  float focus_ = 1.55f;
  std::string focus_want_;
  bool has_focus_ = false;  // a focusing lens (the ultra-wide has none)
  bool nv21_ = false;       // the buffers' chroma order: V,U (this phone) or U,V

  std::shared_ptr<ICameraDeviceSession> session_;
  std::vector<Buf> bufs_;
  std::vector<bool> sent_to_hal_, sent_to_client_;  // the HAL / the client has had this buffer's handle / fd

  std::mutex mu_;
  std::deque<int> free_;
  std::map<int, int64_t> shutter_;  // frame number -> sensor timestamp
  std::map<int, int> in_flight_;    // frame number -> buffer
  int frame_number_ = 0;
  std::vector<uint8_t> settings_;  // sent with the first request and after a change, empty otherwise (the HAL keeps them)
  bool settings_dirty_ = true;
  std::shared_ptr<Client> client_;

  // stats
  int64_t n_results_ = 0, n_errors_ = 0, n_sent_ = 0, skipped_ = 0, results_total_ = 0, t0_ = now_ms();
  int64_t last_ts_ = 0, sum_gap_ns_ = 0, n_gap_ = 0, n_shutters_ = 0;
  bool first_result_ = true, crop_logged_ = false;
  std::atomic<int64_t> exposure_ns_{0};
  std::atomic<int> iso_{0};
  std::atomic<int> night_milli_{0};  // 0 day .. 1000 night, for the frame message
  std::unique_ptr<NightAe> night_;   // ae=night
  std::unique_ptr<CommaAe> comma_;   // ae=comma
  uint32_t tag_select_ = 0, tag_time_ = 0;  // exposure time priority
  int comp_lo_ = 0, comp_hi_ = 0;           // the HAL's compensation range
};

class Callback : public BnCameraDeviceCallback {
 public:
  explicit Callback(HalCam* c) : c_(c) {}
  ndk::ScopedAStatus notify(const std::vector<NotifyMsg>& msgs) override { c_->on_notify(msgs); return ndk::ScopedAStatus::ok(); }
  ndk::ScopedAStatus processCaptureResult(const std::vector<CaptureResult>& results) override {
    c_->on_results(results);
    return ndk::ScopedAStatus::ok();
  }
  ndk::ScopedAStatus requestStreamBuffers(const std::vector<BufferRequest>&, std::vector<StreamBufferRet>*,
                                          BufferRequestStatus* ret) override {
    *ret = BufferRequestStatus::FAILED_UNKNOWN;  // buffers come with the requests (no HAL buffer management)
    return ndk::ScopedAStatus::ok();
  }
  ndk::ScopedAStatus returnStreamBuffers(const std::vector<StreamBuffer>& buffers) override {
    c_->on_returned(buffers);
    return ndk::ScopedAStatus::ok();
  }

 private:
  HalCam* c_;
};

bool HalCam::open(std::shared_ptr<ICameraDevice> dev, const Metadata& ch, const std::string& name) {
  const MetaEntry *bm = ch.get(INFO_SUPPORTED_BUFFER_MANAGEMENT_VERSION), *pd = ch.get(REQUEST_PIPELINE_MAX_DEPTH),
                  *pr = ch.get(REQUEST_PARTIAL_RESULT_COUNT);
  int32_t dver = 0;
  dev->getInterfaceVersion(&dver);
  LOGI("hal: %s device version %d, %zu static entries, buffer management %d, pipeline depth %d, partial results %d", name.c_str(), dver,
       ch.entries.size(), bm ? bm->u8(0) : -1, pd ? pd->u8(0) : -1, pr ? pr->i32(0) : -1);
  const MetaEntry* mfd = ch.get(LENS_INFO_MINIMUM_FOCUS_DISTANCE);
  has_focus_ = mfd && mfd->f32(0) > 0;

  auto cb = ndk::SharedRefBase::make<Callback>(this);
  auto st = dev->open(cb, &session_);
  if (!st.isOk() || !session_) { LOGW("hal: camera %s: open: %s", cam_.c_str(), status_str(st).c_str()); return false; }
  int32_t sver = 0;
  session_->getInterfaceVersion(&sver);
  LOGI("hal: camera %s open, session version %d", cam_.c_str(), sver);

  Stream s;
  s.id = 0;
  s.streamType = StreamType::OUTPUT;
  s.width = width_;
  s.height = height_;
  s.format = (PixelFormat)fmt_;
  s.usage = (BufferUsage)USAGE_CPU_READ_OFTEN;
  s.dataSpace = (Dataspace)DATASPACE_JFIF;
  s.rotation = StreamRotation::ROTATION_0;
  s.physicalCameraId = "";
  s.bufferSize = 0;
  s.groupId = -1;
  s.sensorPixelModesUsed = {meta::SensorPixelMode(0)};                     // ANDROID_SENSOR_PIXEL_MODE_DEFAULT
  s.dynamicRangeProfile = meta::RequestAvailableDynamicRangeProfilesMap(1);  // STANDARD
  s.useCase = meta::ScalerAvailableStreamUseCases(0);                       // DEFAULT
  StreamConfiguration sc;
  sc.streams = {s};
  sc.operationMode = StreamConfigurationMode(0);  // NORMAL
  sc.sessionParams.metadata = Metadata::empty();
  sc.streamConfigCounter = 0;
  sc.multiResolutionInputImage = false;
  std::vector<HalStream> hs;
  st = session_->configureStreams(sc, &hs);
  if (!st.isOk() || hs.empty()) { LOGW("hal: camera %s: configure streams: %s", cam_.c_str(), status_str(st).c_str()); return false; }
  const HalStream& h = hs[0];
  LOGI("hal: stream %dx%d format %#x -> override format %#x, producer usage %#llx, consumer usage %#llx, max buffers %d, dataspace %#x",
       width_, height_, fmt_, (int)h.overrideFormat, (unsigned long long)h.producerUsage, (unsigned long long)h.consumerUsage, h.maxBuffers,
       (int)h.overrideDataSpace);

  int n = std::max(nbuf_wanted_, h.maxBuffers + 2);
  uint64_t usage = USAGE_CPU_READ_OFTEN | (uint64_t)h.producerUsage | (uint64_t)h.consumerUsage;
  int alloc_fmt = (int)h.overrideFormat != 0 ? (int)h.overrideFormat : fmt_;
  bufs_.resize(n);
  sent_to_hal_.assign(n, false);
  sent_to_client_.assign(n, false);
  for (int i = 0; i < n; i++) {
    std::string err;
    if (!Buf::allocate(width_, height_, alloc_fmt, usage, &bufs_[i], &err)) { LOGW("hal: camera %s: %s", cam_.c_str(), err.c_str()); return false; }
    free_.push_back(i);
  }
  LOGI("hal: %d buffers: %s", n, bufs_[0].describe().c_str());
  // Qualcomm gralloc's own format (private_handle_t): NV21 (0x11, 0x113 NV21_ZSL) puts V before U
  int qf = bufs_[0].ints.size() > 6 ? bufs_[0].ints[6] : 0;
  nv21_ = qf == 0x11 || qf == 0x113;

  CameraMetadata def;
  st = session_->constructDefaultRequestSettings(RequestTemplate::VIDEO_RECORD, &def);
  if (!st.isOk()) { LOGW("hal: camera %s: default settings: %s", cam_.c_str(), status_str(st).c_str()); return false; }
  Metadata m = Metadata::parse(def.metadata);
  LOGI("hal: default request settings: %zu entries", m.entries.size());
  m.set_byte(CONTROL_MODE, 1)                         // AUTO
      .set_byte(CONTROL_AE_MODE, 1)                   // ON (the HAL's auto exposure)
      .set_int32(CONTROL_AE_TARGET_FPS_RANGE, {30, 30})  // the sensor's fixed 30 fps, exposure up to 33 ms
      .set_byte(STATISTICS_FACE_DETECT_MODE, 0)
      .set_byte(CONTROL_VIDEO_STABILIZATION_MODE, 0)
      .set_byte(LENS_OPTICAL_STABILIZATION_MODE, 0)
      .set_byte(CONTROL_CAPTURE_INTENT, 3);  // VIDEO_RECORD
  if (has_focus_) m.set_byte(CONTROL_AF_MODE, 0).set_float(LENS_FOCUS_DISTANCE, focus_);  // fixed focus
  // the focal length the plan worked out needs its sensor crop: without it the HAL scales the whole sensor into the
  // capture and the picture is wider than the focal length sent to the chroot says
  if (geo_.crop_w > 0) {
    m.set_int32(SCALER_CROP_REGION, {geo_.crop_x, geo_.crop_y, geo_.crop_w, geo_.crop_h});
    LOGI("hal: sensor crop %d,%d %dx%d", geo_.crop_x, geo_.crop_y, geo_.crop_w, geo_.crop_h);
  }
  if (tune_) {
    // comma's frames are not sharpened: the S20 ISP's edge enhancement draws halos along lane lines and edges
    long v;
    int edge = CommaAe::number(conf_, "edge", &v) && (unsigned long)v < 4 ? (int)v : 0;  // 0 OFF
    m.set_byte(EDGE_MODE, edge);
    const MetaEntry *cr = ch.get(CONTROL_AE_COMPENSATION_RANGE), *cs = ch.get(CONTROL_AE_COMPENSATION_STEP);  // step: a rational
    double step = cs && cs->count >= 1 && cs->i32(1) != 0 ? cs->i32(0) / (double)cs->i32(1) : 0;
    int lo = cr && cr->count >= 2 ? cr->i32(0) : 0, hi = cr && cr->count >= 2 ? cr->i32(1) : 0;
    comp_lo_ = lo;
    comp_hi_ = hi;
    auto ae = conf_.find("ae");
    if (ae != conf_.end() && ae->second == "night") {
      night_.reset(new NightAe(lo, hi, step));
      m.set_byte(NOISE_REDUCTION_MODE, 1);  // FAST (off at night, NightAe)
      m.set_int32(CONTROL_AE_EXPOSURE_COMPENSATION, {0});
      LOGI("hal: camera %s: edge %d, day/night exposure: compensation %d..%d steps of %.3f EV", cam_.c_str(), edge, lo, hi, step);
    } else {
      const MetaEntry *si = ch.get(SENSOR_INFO_SENSITIVITY_RANGE), *se = ch.get(SENSOR_INFO_EXPOSURE_TIME_RANGE);
      int iso_lo = si && si->count >= 2 ? si->i32(0) : 0, iso_hi = si && si->count >= 2 ? si->i32(1) : 0;
      int64_t min_ns = se && se->count >= 2 ? se->i64(0) : 0;
      CommaAe::Sensor sensor;
      bool has = CommaAe::sensor_for(cam_, &sensor);
      comma_.reset(new CommaAe(has ? &sensor : nullptr, CommaAe::config(conf_), iso_lo, iso_hi, min_ns, (float)step));
      const CommaAe::Config& c = comma_->config();
      if (comma_->shutter_on() && !exposure_priority_tags(&tag_select_, &tag_time_)) {
        comma_->no_shutter();
        LOGI("hal: camera %s: no exposure time priority tags: the HAL's auto exposure takes the time", cam_.c_str());
      }
      LOGI("hal: camera %s: comma-like exposure: shutter priority %s, %lld-%lld us, flicker period %lld us (ISO %d..%d, shortest %lld us)",
           cam_.c_str(), comma_->shutter_on() ? "on" : (has ? "off" : "off (no comma camera model for it)"), (long long)(c.min_ns / 1000),
           (long long)(c.max_ns / 1000), (long long)(c.flicker_ns / 1000), iso_lo, iso_hi, (long long)(min_ns / 1000));
      int nr = CommaAe::number(conf_, "noise_reduction", &v) && (unsigned long)v < 5 ? (int)v : 0;  // 0 OFF
      int comp = std::max(lo, std::min(hi, comma_->start_compensation()));
      m.set_byte(NOISE_REDUCTION_MODE, nr).set_int32(CONTROL_AE_EXPOSURE_COMPENSATION, {comp});
      LOGI("hal: camera %s: ae compensation %s %d (%d..%d steps of %.3f EV), noise reduction %d, edge %d", cam_.c_str(),
           c.comp_fixed == CommaAe::FROM_SCENE ? "from the scene, now" : "fixed", comp, lo, hi, step, nr, edge);
    }
  }
  settings_ = m.to_bytes();

  std::thread(&HalCam::serve, this).detach();
  return true;
}

bool HalCam::submit_next(bool* failed) {
  int b;
  {
    std::lock_guard<std::mutex> l(mu_);
    if (free_.empty()) { skipped_++; return false; }
    b = free_.front();
    free_.pop_front();
  }
  if (!submit(b)) { *failed = true; return false; }
  return true;
}

bool HalCam::submit(int b) {
  StreamBuffer out;
  out.streamId = 0;
  out.bufferId = b + 1;
  out.buffer = sent_to_hal_[b] ? empty_handle() : bufs_[b].handle();
  out.status = BufferStatus::OK;
  CaptureRequest r;
  {
    std::lock_guard<std::mutex> l(mu_);
    r.frameNumber = frame_number_++;
    in_flight_[r.frameNumber] = b;
    if (comma_) comma_request_locked(r.frameNumber);
    if (settings_dirty_) r.settings.metadata = settings_;
    settings_dirty_ = false;
  }
  r.fmqSettingsSize = 0;
  r.inputBuffer.streamId = -1;
  r.outputBuffers.push_back(std::move(out));
  std::vector<CaptureRequest> reqs;
  reqs.push_back(std::move(r));
  int32_t done = 0;
  int fn = reqs[0].frameNumber;
  size_t settings_len = reqs[0].settings.metadata.size();
  auto st = session_->processCaptureRequest(reqs, {}, &done);
  if (!st.isOk()) {
    LOGW("hal: camera %s: request %d refused: %s", cam_.c_str(), fn, status_str(st).c_str());
    std::lock_guard<std::mutex> l(mu_);
    in_flight_.erase(fn);
    free_.push_back(b);
    return false;
  }
  if (done != 1) LOGW("hal: request %d: HAL took %d", fn, done);
  if (fn < 3) LOGI("hal: camera %s request %d (buffer %d%s) accepted", cam_.c_str(), fn, b,
                   fn == 0 ? (", settings " + std::to_string(settings_len) + " bytes").c_str() : "");
  sent_to_hal_[b] = true;
  return true;
}

// focus.txt's text: "auto" (continuous autofocus), "<n>d" (that HAL focus value), "inf", or "" (1.55)
void HalCam::set_focus(const std::string& want) {
  std::lock_guard<std::mutex> l(mu_);
  if (!has_focus_ || want == focus_want_ || settings_.empty()) return;
  focus_want_ = want;
  Metadata m = Metadata::parse(settings_);
  if (want == "auto") {
    m.set_byte(CONTROL_AF_MODE, 3);  // CONTINUOUS_VIDEO
    LOGI("hal: camera %s: continuous autofocus", cam_.c_str());
  } else {
    float d = 1.55f;
    if (want == "inf") d = 0;
    else if (want.size() > 1 && want.back() == 'd') {
      char* end = nullptr;
      float v = strtof(want.c_str(), &end);
      if (end == want.c_str() + want.size() - 1) d = v;
    }
    m.set_byte(CONTROL_AF_MODE, 0).set_float(LENS_FOCUS_DISTANCE, d);
    LOGI("hal: camera %s: focus fixed at %.2f", cam_.c_str(), d);
  }
  settings_ = m.to_bytes();
  settings_dirty_ = true;
}

// before a request (under the lock): the shutter time and compensation the comma-like exposure wants sent with it
void HalCam::comma_request_locked(int fn) {
  CommaAe::Change c = comma_->request((uint32_t)fn);
  if ((!c.shutter && !c.compensation) || settings_.empty()) return;
  Metadata m = Metadata::parse(settings_);
  if (c.shutter) m.set_int32(tag_select_, {1}).set_int64(tag_time_, c.shutter_ns);  // 1: exposure time priority
  if (c.compensation) m.set_int32(CONTROL_AE_EXPOSURE_COMPENSATION, {std::max(comp_lo_, std::min(comp_hi_, c.compensation_value))});
  settings_ = m.to_bytes();
  settings_dirty_ = true;
  if (c.log)
    LOGI("hal: camera %s: shutter priority %lld us (was %lld us, at %lld us ISO %d), compensation %d, night %.2f", cam_.c_str(),
         (long long)(c.shutter_ns / 1000), (long long)(c.was_ns / 1000), (long long)(comma_->last_exposure_ns() / 1000), comma_->last_iso(),
         comma_->compensation(), comma_->night());
}

// a result's exposure: the comma-like exposure (CommaAe) or the day/night settings (NightAe) follow it
void HalCam::exposure(int64_t exp_ns, int sens) {
  exposure_ns_ = exp_ns;
  iso_ = sens;
  if (comma_) {
    std::lock_guard<std::mutex> l(mu_);
    comma_->result(exp_ns, sens);
    night_milli_ = (int)NightAe::java_round(comma_->night() * 1000);
    return;
  }
  if (!night_) return;
  std::lock_guard<std::mutex> l(mu_);
  bool changed = night_->update(exp_ns, sens);
  night_milli_ = (int)NightAe::java_round(night_->night() * 1000);
  if (!changed || settings_.empty()) return;
  Metadata m = Metadata::parse(settings_);
  m.set_int32(CONTROL_AE_EXPOSURE_COMPENSATION, {night_->compensation()}).set_byte(NOISE_REDUCTION_MODE, night_->noise_reduction_off() ? 0 : 1);
  settings_ = m.to_bytes();
  settings_dirty_ = true;
  LOGI("hal: camera %s: night %.2f (exposure %.1f ms, ISO %d): compensation %+.2f EV, noise reduction %s", cam_.c_str(), night_->night(),
       exp_ns / 1e6, sens, night_->compensation_ev(), night_->noise_reduction_off() ? "off" : "on");
}

void HalCam::close() {
  wake_lock(wake_name_, false);
  if (!session_) return;
  session_->flush();
  session_->close();
  LOGI("hal: camera %s closed", cam_.c_str());
}

std::string HalCam::stats() {
  std::lock_guard<std::mutex> l(mu_);
  double t = (now_ms() - t0_) / 1000.0;
  char b[400];
  snprintf(b, sizeof(b),
           "hal: camera %s: %.1f frames/s from the HAL, %.1f/s to the client, %lld errors, %lld request slots without a free buffer, frame gap %.1f ms%s",
           cam_.c_str(), n_results_ / t, n_sent_ / t, (long long)n_errors_, (long long)skipped_, n_gap_ > 0 ? sum_gap_ns_ / 1e6 / n_gap_ : 0.0,
           client_ ? ", client on" : "");
  n_results_ = n_sent_ = n_errors_ = skipped_ = 0;
  sum_gap_ns_ = n_gap_ = 0;
  t0_ = now_ms();
  return b;
}

// the frame message's exposure word: exposure time in us (bits 0-19) and night 0..1000 (bits 20-29)
int HalCam::exposure_word() {
  int64_t us = std::max<int64_t>(0, std::min<int64_t>(exposure_ns_ / 1000, 0xfffff));
  int n = night_milli_;
  return (int)us | (std::min(n, 1000) << 20);
}

bool HalCam::send_all(int fd, const void* data, size_t n, int pass_fd) {
  const char* p = (const char*)data;
  while (n > 0) {
    iovec iov = {(void*)p, n};
    msghdr msg = {};
    msg.msg_iov = &iov;
    msg.msg_iovlen = 1;
    char ctrl[CMSG_SPACE(sizeof(int))];
    if (pass_fd >= 0) {
      memset(ctrl, 0, sizeof(ctrl));
      msg.msg_control = ctrl;
      msg.msg_controllen = sizeof(ctrl);
      cmsghdr* c = CMSG_FIRSTHDR(&msg);
      c->cmsg_level = SOL_SOCKET;
      c->cmsg_type = SCM_RIGHTS;
      c->cmsg_len = CMSG_LEN(sizeof(int));
      memcpy(CMSG_DATA(c), &pass_fd, sizeof(int));
    }
    ssize_t k = sendmsg(fd, &msg, MSG_NOSIGNAL);
    if (k < 0) {
      if (errno == EINTR) continue;
      return false;
    }
    p += k;
    n -= k;
    pass_fd = -1;  // the fd went with the first bytes
  }
  return true;
}

// a filled buffer: to the client if one is connected, else straight back to the HAL. Under the lock: a client switch
// cannot come between sending a buffer and marking it as the client's
void HalCam::deliver(int b, int fn, int64_t ts) {
  std::unique_lock<std::mutex> l(mu_);
  bool sent = false;
  std::shared_ptr<Client> c = client_;
  if (c) {
    const Buf& g = bufs_[b];
    bool with_fd = !sent_to_client_[b];
    int32_t m[16] = {};
    int iso = std::max(0, std::min((int)iso_, 0x7fffff));
    m[0] = MAGIC_FRAME;
    m[1] = 1;
    m[2] = b;
    m[3] = (with_fd ? 1 : 0) | (iso << 8);
    m[4] = g.width;
    m[5] = g.height;
    m[6] = g.stride;
    m[7] = g.scanlines;
    m[8] = g.format;
    m[9] = g.size;
    int64_t fn64 = fn;
    memcpy(&m[10], &fn64, 8);
    memcpy(&m[12], &ts, 8);
    m[14] = g.stride * g.scanlines;
    m[15] = exposure_word();
    if (send_all(c->fd, m, sizeof(m), with_fd ? g.fd0() : -1)) {
      sent_to_client_[b] = true;
      sent = true;
      n_sent_++;
    } else {
      LOGW("hal: camera %s: client gone: %s", cam_.c_str(), strerror(errno));
      drop_client_locked(c);
    }
  }
  if (!sent) {
    free_.push_back(b);
  }
}

void HalCam::release(int b) {
  std::lock_guard<std::mutex> l(mu_);
  free_.push_back(b);
}

// drop this client if it still is the current one (an older one is only shut down: its reader closes it); the
// buffers the client held come back, and a new client gets the fds again
void HalCam::drop_client_locked(const std::shared_ptr<Client>& which) {
  if (!which) return;
  shutdown(which->fd, SHUT_RDWR);
  if (which != client_) return;
  client_.reset();
  wake_lock(wake_name_, false);
  for (size_t i = 0; i < bufs_.size(); i++) {
    bool in_flight = false;
    for (auto& f : in_flight_) in_flight |= f.second == (int)i;
    if (sent_to_client_[i] && std::find(free_.begin(), free_.end(), (int)i) == free_.end() && !in_flight) free_.push_back(i);
    sent_to_client_[i] = false;
  }
}

// accepts clients; each one's releases are read on a thread of its own, so a new client (s20camerad starting while the
// preview is connected) is taken at once and the older one closed
void HalCam::serve() {
  int ss = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  sockaddr_un a = {};
  a.sun_family = AF_UNIX;
  memcpy(a.sun_path + 1, sock_name_.data(), sock_name_.size());  // abstract: a leading 0
  socklen_t len = offsetof(sockaddr_un, sun_path) + 1 + sock_name_.size();
  if (ss < 0 || bind(ss, (sockaddr*)&a, len) != 0 || listen(ss, 4) != 0) {
    LOGW("hal: socket @%s: %s", sock_name_.c_str(), strerror(errno));
    return;
  }
  LOGI("hal: frames on @%s", sock_name_.c_str());
  while (true) {
    int fd = accept4(ss, nullptr, nullptr, SOCK_CLOEXEC);
    if (fd < 0) {
      if (errno == EINTR) continue;
      LOGW("hal: socket @%s: %s", sock_name_.c_str(), strerror(errno));
      return;
    }
    timeval tv = {2, 0};  // a client that stops reading is dropped instead of holding the HAL's callback thread
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    auto c = std::make_shared<Client>(Client{fd});
    {
      std::lock_guard<std::mutex> l(mu_);
      if (client_) { LOGW("hal: camera %s: a second client, closing the first", cam_.c_str()); drop_client_locked(client_); }
    }
    // type 2, once: where the capture goes in the frame, and the chroma order
    Geometry g = geo_;
    int32_t hello[16] = {};
    hello[0] = MAGIC_FRAME;
    hello[1] = 2;
    hello[2] = g.out_w;
    hello[3] = g.out_h;
    hello[4] = g.cut_x;
    hello[5] = g.cut_y;
    hello[6] = g.cut_w;
    hello[7] = g.cut_h;
    hello[8] = g.off_x;
    hello[9] = g.off_y;
    memcpy(&hello[10], &g.focal, 4);
    hello[11] = nv21_ ? 1 : 0;
    hello[12] = atoi(cam_.c_str());
    if (!send_all(fd, hello, sizeof(hello), -1)) {
      LOGW("hal: camera %s: client setup failed: %s", cam_.c_str(), strerror(errno));
      ::close(fd);
      continue;
    }
    {
      std::lock_guard<std::mutex> l(mu_);
      client_ = c;
      wake_lock(wake_name_, true);
    }
    LOGI("hal: camera %s: client connected (screen on, no suspend while it is)", cam_.c_str());
    wake_screen();
    std::thread(&HalCam::read_releases, this, c).detach();
  }
}

void HalCam::read_releases(std::shared_ptr<Client> c) {
  uint32_t r[2];
  while (true) {
    size_t got = 0;
    while (got < sizeof(r)) {
      ssize_t k = read(c->fd, (char*)r + got, sizeof(r) - got);
      if (k < 0 && errno == EINTR) continue;
      if (k <= 0) goto gone;
      got += k;
    }
    {
      std::lock_guard<std::mutex> l(mu_);
      // releases from a client that was already replaced are stale: its buffers came back when it was dropped
      int idx = (int)r[1];
      if (r[0] == MAGIC_RELEASE && idx >= 0 && idx < (int)bufs_.size() && client_ == c) free_.push_back(idx);
    }
  }
gone:
  LOGI("hal: camera %s: client disconnected", cam_.c_str());
  {
    std::lock_guard<std::mutex> l(mu_);
    drop_client_locked(c);
  }
  ::close(c->fd);
}

void HalCam::on_notify(const std::vector<NotifyMsg>& msgs) {
  for (auto& m : msgs) {
    if (m.getTag() == NotifyMsg::shutter) {
      const ShutterMsg& s = m.get<NotifyMsg::shutter>();
      std::lock_guard<std::mutex> l(mu_);
      shutter_[s.frameNumber] = s.timestamp;
      n_shutters_++;
    } else if (m.getTag() == NotifyMsg::error) {
      const ErrorMsg& e = m.get<NotifyMsg::error>();
      {
        std::lock_guard<std::mutex> l(mu_);
        n_errors_++;
      }
      LOGW("hal: error frame %d stream %d code %d", e.frameNumber, e.errorStreamId, (int)e.errorCode);
    }
  }
}

void HalCam::on_results(const std::vector<CaptureResult>& results) {
  for (auto& r : results) {
    if (first_result_) {
      first_result_ = false;
      LOGI("hal: camera %s first result: frame %d, %zu buffers, metadata %zu bytes (+%lld in the queue), partial %d", cam_.c_str(), r.frameNumber,
           r.outputBuffers.size(), r.result.metadata.size(), (long long)r.fmqResultSize, r.partialResult);
    }
    if (!r.result.metadata.empty()) {
      Metadata rm = Metadata::parse(r.result.metadata);
      const MetaEntry* e = rm.get(SCALER_CROP_REGION);
      if (!crop_logged_ && e && e->count >= 4) {
        crop_logged_ = true;
        LOGI("hal: camera %s applies sensor crop %d,%d %dx%d", cam_.c_str(), e->i32(0), e->i32(1), e->i32(2), e->i32(3));
      }
      const MetaEntry *et = rm.get(SENSOR_EXPOSURE_TIME), *es = rm.get(SENSOR_SENSITIVITY);
      if (et && es && et->count >= 1 && es->count >= 1) exposure(et->i64(0), es->i32(0));
    }
    for (auto& sb : r.outputBuffers) {
      wait_fence(sb.releaseFence);
      // which buffer: by frame number (the HAL need not echo bufferId; the camera service also tracks buffers by frame
      // number and stream)
      int b;
      int64_t ts;
      {
        std::lock_guard<std::mutex> l(mu_);
        auto fb = in_flight_.find(r.frameNumber);
        b = fb != in_flight_.end() ? fb->second : (int)sb.bufferId - 1;
        if (fb != in_flight_.end()) in_flight_.erase(fb);
        auto t = shutter_.find(r.frameNumber);
        ts = t != shutter_.end() ? t->second : 0;
        if (t != shutter_.end()) shutter_.erase(t);
        n_results_++;
        results_total_++;
        if (ts > 0 && last_ts_ > 0 && ts > last_ts_) { sum_gap_ns_ += ts - last_ts_; n_gap_++; }
        if (ts > 0) last_ts_ = ts;
      }
      if (b < 0 || b >= (int)bufs_.size()) {
        LOGW("hal: result for an unknown buffer (frame %d, id %lld)", r.frameNumber, (long long)sb.bufferId);
        continue;
      }
      if (sb.status != BufferStatus::OK) {
        {
          std::lock_guard<std::mutex> l(mu_);
          n_errors_++;
        }
        release(b);
        continue;
      }
      deliver(b, r.frameNumber, ts);
    }
  }
}

void HalCam::on_returned(const std::vector<StreamBuffer>& buffers) {
  for (auto& sb : buffers) {
    int b = (int)sb.bufferId - 1;
    if (b >= 0 && b < (int)bufs_.size()) release(b);
  }
}

// ---- the program (HalAuto.java)

static std::map<std::string, std::string> with_conf(const std::map<std::string, std::string>& o, const char* path) {
  std::map<std::string, std::string> m;
  std::ifstream f(path);
  std::string line;
  auto trim = [](std::string s) {
    size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
  };
  while (std::getline(f, line)) {
    line = trim(line);
    size_t eq = line.find('=');
    if (line.empty() || line[0] == '#' || eq == std::string::npos || eq == 0) continue;
    m[trim(line.substr(0, eq))] = trim(line.substr(eq + 1));
  }
  if (!m.empty()) {
    std::string s;
    for (auto& kv : m) s += (s.empty() ? "" : ", ") + kv.first + "=" + kv.second;
    LOGI("camera.conf: {%s}", s.c_str());
  }
  for (auto& kv : o) m[kv.first] = kv.second;
  return m;
}

static std::string get(const std::map<std::string, std::string>& o, const char* k, const char* def) {
  auto it = o.find(k);
  return it != o.end() ? it->second : def;
}

static std::string read_focus() {
  std::ifstream f(FOCUS_FILE);
  std::string s;
  std::getline(f, s);
  size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
  return a == std::string::npos ? "" : s.substr(a, b - a + 1);
}

static Geometry geometry(const Plan& p) {
  Geometry g;
  g.out_w = p.out_w; g.out_h = p.out_h;
  g.cut_x = p.cut_x; g.cut_y = p.cut_y; g.cut_w = p.cut_w; g.cut_h = p.cut_h;
  g.off_x = p.off_x; g.off_y = p.off_y;
  g.focal = p.focal;
  g.crop_x = p.crop_l; g.crop_y = p.crop_t; g.crop_w = p.crop_r - p.crop_l; g.crop_h = p.crop_b - p.crop_t;
  return g;
}

// a camera on the HAL: its device, static metadata and plan
struct Opened {
  std::string name;
  std::shared_ptr<ICameraDevice> dev;
  Metadata ch;
  Plan plan;
};

static bool prepare(const std::string& cam, int ow, int oh, float focal, float fx_scale, float tcx, float tcy, Opened* o) {
  o->name = device_name(cam);
  if (o->name.empty()) { LOGW("hal: camera %s not on the provider", cam.c_str()); return false; }
  auto st = provider()->getCameraDeviceInterface(o->name, &o->dev);
  if (!st.isOk() || !o->dev) { LOGW("hal: %s: %s", o->name.c_str(), status_str(st).c_str()); return false; }
  CameraMetadata cm;
  st = o->dev->getCameraCharacteristics(&cm);
  if (!st.isOk()) { LOGW("hal: %s characteristics: %s", o->name.c_str(), status_str(st).c_str()); return false; }
  o->ch = Metadata::parse(cm.metadata);
  CamInfo ci;
  std::string err;
  if (!cam_info(o->ch, &ci, &err)) { LOGW("hal: camera %s: %s", cam.c_str(), err.c_str()); return false; }
  o->plan = make_plan(cam, ci, ow, oh, focal, fx_scale, tcx, tcy);
  if (!o->plan.ok) { LOGW("hal: %s", o->plan.error.c_str()); return false; }
  LOGI("plan %s", o->plan.str().c_str());
  // the lens position the HAL reports (for checking the two cameras' angle to each other; not used yet)
  const MetaEntry *q = o->ch.get(LENS_POSE_ROTATION), *t = o->ch.get(LENS_POSE_TRANSLATION);
  if (q && t && q->count >= 4 && t->count >= 3)
    LOGI("camera %s lens pose: rotation [%g, %g, %g, %g], translation [%g, %g, %g]", cam.c_str(), q->f32(0), q->f32(1), q->f32(2), q->f32(3),
         t->f32(0), t->f32(1), t->f32(2));
  return true;
}

static volatile sig_atomic_t g_stop = 0;
static void on_signal(int) { g_stop = 1; }

static int run(const std::map<std::string, std::string>& args) {
  auto o = with_conf(args, CONF_FILE);
  std::string road = get(o, "road", "0"), wide = get(o, "wide", "2");
  int ow = 1928, oh = 1208;
  sscanf(get(o, "out", "1928x1208").c_str(), "%dx%d", &ow, &oh);
  float wcx = 974, wcy = 599;
  sscanf(get(o, "widec", "974,599").c_str(), "%f , %f", &wcx, &wcy);
  float roadf = strtof(get(o, "roadf", "2648").c_str(), nullptr), roadfx = strtof(get(o, "roadfx", "1").c_str(), nullptr);
  float widef = strtof(get(o, "widef", "608").c_str(), nullptr);
  bool isp = get(o, "isp", "1") != "0";

  if (!start_binder_threads(4)) { LOGW("hal: no binder thread pool (%s)", shim_error()); return 1; }
  if (!provider()) { LOGW("hal: no camera provider %s (%s)", PROVIDER, shim_error()); return 1; }
  int32_t pver = 0;
  provider()->getInterfaceVersion(&pver);
  LOGI("hal: provider %s version %d", PROVIDER, pver);
  std::vector<std::string> ids;
  provider()->getCameraIdList(&ids);
  for (auto& id : ids) LOGI("hal: camera %s", id.c_str());

  Opened ro, wo;
  if (!prepare(road, ow, oh, roadf, roadfx, ow / 2.f, oh / 2.f, &ro)) return 1;
  if (!prepare(wide, ow, oh, widef, 1.f, wcx, wcy, &wo)) return 1;
  HalCam r(road, ro.plan.cap_w, ro.plan.cap_h, geometry(ro.plan), isp, o);
  HalCam w(wide, wo.plan.cap_w, wo.plan.cap_h, geometry(wo.plan), isp, o);
  if (!r.open(ro.dev, ro.ch, ro.name)) return 1;
  if (!w.open(wo.dev, wo.ch, wo.name)) { r.close(); return 1; }
  LOGI("streaming cameras %s (road) and %s (wide) from the HAL, 20 requests a second each", road.c_str(), wide.c_str());

  int rc = 0;
  int64_t start = now_ms(), next = start, t_focus = 0, t_log = start;
  bool checked = false;
  while (!g_stop) {
    bool failed = false;
    r.submit_next(&failed);
    w.submit_next(&failed);
    if (failed) { rc = 2; break; }
    int64_t now = now_ms();
    if (now - t_focus > 1000) { r.set_focus(read_focus()); t_focus = now; }
    if (now - t_log > 10000) {
      LOGI("%s", r.stats().c_str());
      LOGI("%s", w.stats().c_str());
      r.keep_awake();
      w.keep_awake();
      t_log = now;
    }
    // no frame at all from a camera in the first 15 s: this program does not work here (the Java bridge then)
    if (!checked && now - start > 15000) {
      checked = true;
      if (r.results_total() == 0 || w.results_total() == 0) {
        LOGW("hal: no frames in 15 s (road %lld, wide %lld): stopping", (long long)r.results_total(), (long long)w.results_total());
        rc = 3;
        break;
      }
    }
    next += 50;
    if (next < now - 100) next = now;  // fell behind (a slow call): start the grid again
    if (next > now) usleep((next - now) * 1000);
  }
  r.close();
  w.close();
  LOGI("stopped (%d)", rc);
  return rc;
}

}  // namespace s20

int main(int argc, char** argv) {
  signal(SIGPIPE, SIG_IGN);
  signal(SIGHUP, SIG_IGN);
  struct sigaction sa = {};
  sa.sa_handler = s20::on_signal;
  sigaction(SIGTERM, &sa, nullptr);
  sigaction(SIGINT, &sa, nullptr);
  std::map<std::string, std::string> args;
  for (int i = 1; i < argc; i++) {
    const char* eq = strchr(argv[i], '=');
    if (eq) args[std::string(argv[i], eq - argv[i])] = eq + 1;
  }
  int rc = s20::run(args);
  fflush(stdout);
  _exit(rc);  // no destructors: the HAL's binder threads may still be finishing a callback
}
