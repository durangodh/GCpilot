#include "shim.h"

#include <dlfcn.h>

#include <android/binder_stability.h>

namespace {
const char* g_error = "";

void* sym(const char* lib, const char* name) {
  void* h = dlopen(lib, RTLD_NOW | RTLD_NOLOAD);
  if (!h) h = dlopen(lib, RTLD_NOW);
  void* f = h ? dlsym(h, name) : nullptr;
  if (!f) g_error = name;
  return f;
}
}  // namespace

// the AIDL-generated code calls this for the callback binder the HAL calls into (VINTF, or a vendor HAL refuses it)
extern "C" void AIBinder_markVintfStability(AIBinder* binder) {
  static auto f = (void (*)(AIBinder*))sym("libbinder_ndk.so", "AIBinder_markVintfStability");
  if (f) f(binder);
}

namespace s20 {

// a declared VINTF HAL: waited for (it may still be starting); else looked up once (Java: ServiceManager
// waitForDeclaredService, else getService)
AIBinder* wait_for_service(const char* name) {
  static auto declared = (bool (*)(const char*))sym("libbinder_ndk.so", "AServiceManager_isDeclared");
  static auto wait = (AIBinder * (*)(const char*)) sym("libbinder_ndk.so", "AServiceManager_waitForService");
  if (declared && wait && declared(name)) return wait(name);
  static auto get = (AIBinder * (*)(const char*)) sym("libbinder_ndk.so", "AServiceManager_getService");
  return get ? get(name) : nullptr;
}

bool start_binder_threads(int max_threads) {
  static auto set_max = (bool (*)(uint32_t))sym("libbinder_ndk.so", "ABinderProcess_setThreadPoolMaxThreadCount");
  static auto start = (void (*)())sym("libbinder_ndk.so", "ABinderProcess_startThreadPool");
  if (!start) return false;
  if (set_max) set_max(max_threads);
  start();
  return true;
}

const native_handle_t* buffer_handle(const AHardwareBuffer* b) {
  static auto f = (const native_handle_t* (*)(const AHardwareBuffer*))sym("libnativewindow.so", "AHardwareBuffer_getNativeHandle");
  return f ? f(b) : nullptr;
}

const char* shim_error() { return g_error; }

}  // namespace s20
