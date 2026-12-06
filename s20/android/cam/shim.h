// The few calls the native camera bridge needs that the public NDK does not link against: the phone's own
// libbinder_ndk.so and libnativewindow.so have them (for system and vendor programs), looked up at run time.
#pragma once

#include <android/binder_ibinder.h>
#include <android/hardware_buffer.h>

// libcutils' native_handle_t: fds first, then ints
typedef struct native_handle {
  int version;
  int numFds;
  int numInts;
  int data[0];
} native_handle_t;

namespace s20 {
AIBinder* wait_for_service(const char* name);  // AServiceManager_waitForService, else _getService; null if none
bool start_binder_threads(int max_threads);     // ABinderProcess_setThreadPoolMaxThreadCount + _startThreadPool
const native_handle_t* buffer_handle(const AHardwareBuffer* b);  // AHardwareBuffer_getNativeHandle
const char* shim_error();                       // what was missing, after a call returned null / false
}  // namespace s20
