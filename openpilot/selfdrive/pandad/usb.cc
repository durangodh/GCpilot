// s20: an external panda (red panda) on the phone's USB (OTG), over libusb. comma's own devices have the panda on SPI
// (spi.cc); this is the USB side of the same interface (panda_comms.h), used by Panda when a USB panda is plugged in.
#include "selfdrive/pandad/panda_comms.h"

#include <libusb-1.0/libusb.h>

#include <memory>
#include <stdexcept>

#include "common/swaglog.h"
#include "common/timing.h"

namespace {

// the panda's USB ids: comma's registered vendor id and the older one, the app (not the bootstub)
const uint16_t PANDA_VIDS[] = {0x3801, 0xbbaa};
const uint16_t PANDA_PID = 0xddcc;

// a request that waits for ever when it is not answered would stop pandad: bound every transfer
const unsigned int CONTROL_TIMEOUT_MS = 1000;
const unsigned int BULK_READ_TIMEOUT_MS = 10;   // no CAN waiting: come back empty, the 100 Hz loop goes on
const unsigned int BULK_WRITE_TIMEOUT_MS = 5;   // the panda NAKs while its TX buffers are full: drop after 5 ms
const int CONTROL_TRIES = 3;
// a panda that stops answering without going away (wedged, or re-enumerated after a power dip, which leaves this
// handle on a dead address with IO / pipe errors instead of NO_DEVICE): given up after this long without an answer,
// so pandad exits and pandad.py connects to it again (the panda drops its safety mode 5 s after its last heartbeat)
const uint64_t NO_ANSWER_NS = 2000000000ULL;

bool is_panda(const libusb_device_descriptor &d) {
  if (d.idProduct != PANDA_PID) return false;
  for (uint16_t vid : PANDA_VIDS) {
    if (d.idVendor == vid) return true;
  }
  return false;
}

libusb_context *new_ctx() {
  libusb_context *c = nullptr;
  if (libusb_init(&c) != 0) {
    LOGE("libusb init failed");
    return nullptr;
  }
  return c;
}

// the serial (its string descriptor); empty when it cannot be read
std::string read_serial(libusb_device_handle *h, const libusb_device_descriptor &d) {
  unsigned char buf[64] = {0};
  int n = libusb_get_string_descriptor_ascii(h, d.iSerialNumber, buf, sizeof(buf));
  return n > 0 ? std::string((char *)buf, n) : std::string();
}

}  // namespace

PandaUsbHandle::PandaUsbHandle(std::string serial) {
  ctx = new_ctx();
  if (ctx == nullptr) {
    throw std::runtime_error("Error connecting to panda over USB: libusb init");
  }

  libusb_device **devs = nullptr;
  ssize_t n = libusb_get_device_list(ctx, &devs);
  for (ssize_t i = 0; i < n && dev == nullptr; i++) {
    libusb_device_descriptor d;
    if (libusb_get_device_descriptor(devs[i], &d) != 0 || !is_panda(d)) continue;
    libusb_device_handle *h = nullptr;
    if (libusb_open(devs[i], &h) != 0 || h == nullptr) continue;
    std::string s = read_serial(h, d);
    if (!s.empty() && (serial.empty() || serial == s)) {
      dev = h;
      hw_serial = s;
    } else {
      libusb_close(h);
    }
  }
  if (devs != nullptr) libusb_free_device_list(devs, 1);

  int err = -1;
  if (dev != nullptr) {
    if (libusb_kernel_driver_active(dev, 0) == 1) libusb_detach_kernel_driver(dev, 0);
    err = libusb_set_configuration(dev, 1);
    if (err == 0) err = libusb_claim_interface(dev, 0);
  }
  if (err != 0) {
    LOGE("USB panda %s: %s", serial.c_str(), dev == nullptr ? "not found" : libusb_strerror((libusb_error)err));
    cleanup();
    throw std::runtime_error("Error connecting to panda over USB");
  }
  last_answer_ns = nanos_since_boot();
}

PandaUsbHandle::~PandaUsbHandle() {
  std::lock_guard lk(hw_lock);
  cleanup();
  connected = false;
}

void PandaUsbHandle::cleanup() {
  if (dev != nullptr) {
    libusb_release_interface(dev, 0);
    libusb_close(dev);
    dev = nullptr;
  }
  if (ctx != nullptr) {
    libusb_exit(ctx);
    ctx = nullptr;
  }
}

std::vector<std::string> PandaUsbHandle::list() {
  static std::unique_ptr<libusb_context, decltype(&libusb_exit)> c(new_ctx(), libusb_exit);
  std::vector<std::string> serials;
  if (!c) return serials;

  libusb_device **devs = nullptr;
  ssize_t n = libusb_get_device_list(c.get(), &devs);
  for (ssize_t i = 0; i < n; i++) {
    libusb_device_descriptor d;
    if (libusb_get_device_descriptor(devs[i], &d) != 0 || !is_panda(d)) continue;
    libusb_device_handle *h = nullptr;
    if (libusb_open(devs[i], &h) != 0 || h == nullptr) {
      LOGW("USB panda found but cannot be opened");
      continue;
    }
    std::string s = read_serial(h, d);
    libusb_close(h);
    if (!s.empty()) serials.push_back(s);
  }
  if (devs != nullptr) libusb_free_device_list(devs, 1);
  return serials;
}

// true: no retry (the device is gone, or a timeout, which already waited)
bool PandaUsbHandle::usb_error(int err, const char *func) {
  LOGE_100("USB panda: %s in %s", libusb_strerror((libusb_error)err), func);
  if (err == LIBUSB_ERROR_NO_DEVICE) {
    LOGE("USB panda: connection lost");
    connected = false;
    return true;
  }
  if (nanos_since_boot() - last_answer_ns > NO_ANSWER_NS) {
    LOGE("USB panda: no answer for %.1f s (%s), connection lost", (nanos_since_boot() - last_answer_ns) / 1e9,
         libusb_strerror((libusb_error)err));
    connected = false;
    return true;
  }
  return err == LIBUSB_ERROR_TIMEOUT;
}

int PandaUsbHandle::control_write(uint8_t request, uint16_t param1, uint16_t param2, unsigned int timeout) {
  if (!connected) return LIBUSB_ERROR_NO_DEVICE;
  const uint8_t type = LIBUSB_ENDPOINT_OUT | LIBUSB_REQUEST_TYPE_VENDOR | LIBUSB_RECIPIENT_DEVICE;
  std::lock_guard lk(hw_lock);
  int err = LIBUSB_ERROR_OTHER;
  for (int i = 0; i < CONTROL_TRIES; i++) {
    err = libusb_control_transfer(dev, type, request, param1, param2, nullptr, 0, timeout ? timeout : CONTROL_TIMEOUT_MS);
    if (err >= 0) last_answer_ns = nanos_since_boot();
    if (err >= 0 || usb_error(err, __func__)) break;
  }
  return err;
}

int PandaUsbHandle::control_read(uint8_t request, uint16_t param1, uint16_t param2, unsigned char *data, uint16_t length, unsigned int timeout) {
  if (!connected) return LIBUSB_ERROR_NO_DEVICE;
  const uint8_t type = LIBUSB_ENDPOINT_IN | LIBUSB_REQUEST_TYPE_VENDOR | LIBUSB_RECIPIENT_DEVICE;
  std::lock_guard lk(hw_lock);
  int err = LIBUSB_ERROR_OTHER;
  for (int i = 0; i < CONTROL_TRIES; i++) {
    err = libusb_control_transfer(dev, type, request, param1, param2, data, length, timeout ? timeout : CONTROL_TIMEOUT_MS);
    if (err >= 0) last_answer_ns = nanos_since_boot();
    if (err >= 0 || usb_error(err, __func__)) break;
  }
  return err;
}

int PandaUsbHandle::bulk_write(unsigned char endpoint, unsigned char *data, int length, unsigned int timeout) {
  if (!connected) return 0;
  std::lock_guard lk(hw_lock);
  int done = 0;
  int err = libusb_bulk_transfer(dev, endpoint, data, length, &done, timeout ? timeout : BULK_WRITE_TIMEOUT_MS);
  if (err == 0) {
    last_answer_ns = nanos_since_boot();
  } else if (err == LIBUSB_ERROR_TIMEOUT) {
    LOGW("USB panda: transmit buffer full, %d of %d bytes sent", done, length);
  } else {
    usb_error(err, __func__);
  }
  return done;
}

int PandaUsbHandle::bulk_read(unsigned char endpoint, unsigned char *data, int length, unsigned int timeout) {
  if (!connected) return 0;
  std::lock_guard lk(hw_lock);
  int done = 0;
  int err = libusb_bulk_transfer(dev, endpoint, data, length, &done, timeout ? timeout : BULK_READ_TIMEOUT_MS);
  if (err == 0) {
    last_answer_ns = nanos_since_boot();
  } else if (err != LIBUSB_ERROR_TIMEOUT) {  // a timeout: no CAN waiting (a mute panda shows on the control reads)
    usb_error(err, __func__);
  }
  return done;
}
