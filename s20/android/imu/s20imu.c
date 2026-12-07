#define _GNU_SOURCE  // accept4 (stream.h)
// s20imu: the phone's accelerometer and gyroscope -> imu.ring, a native program (Android NDK) in place of the Java
// bridge (s20cam imu): no Java runtime between the sensor service and the ring (garbage collection pauses, a handler
// thread at normal priority), and the reading thread at a realtime priority. Same ring as the Java bridge
// (ring.h), so s20sensord and autostart.sh's IMU watch read it as before; autostart.sh falls back to the Java bridge
// when this one cannot start or gets no data.
// Each reading also goes out at once on the sensor stream (stream.h, @s20-sensors), the phone ROM's way: s20sensord
// reads it there (blocking, published the moment it comes) and the ring only when no stream is up (the Java bridge).
//   s20imu [ring path] [period us] [package]
// Every 10 s: each sensor's rate, and how old the readings were when they got here (the sensor service's delay;
// locationd drops a reading more than 100 ms from its log time).
#include <pthread.h>
#include <stdatomic.h>

#include <android/looper.h>
#include <android/sensor.h>
#include <errno.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>

#include "ring.h"
#include "stream.h"

#ifndef ASENSOR_TYPE_GYROSCOPE_UNCALIBRATED
#define ASENSOR_TYPE_GYROSCOPE_UNCALIBRATED 16
#endif

#define LOOPER_ID 1
#define LATE_NS 50000000LL  // a reading this old when it got here counts as late (locationd drops them past 100 ms)
#define STATS_NS 10000000000LL

static volatile sig_atomic_t stop;
static void on_signal(int sig) {
  (void)sig;
  stop = 1;
}

static int64_t now_ns(clockid_t clock) {
  struct timespec t;
  clock_gettime(clock, &t);
  return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec;
}

static void say(const char *fmt, ...);

// the sensor stream's reader (-1 none): the accepting thread puts a new one in, the reading loop drops a gone one
static atomic_int reader = -1;
static atomic_ullong stream_dropped;

static void *accept_loop(void *arg) {
  int lfd = *(int *)arg;
  while (1) {
    int fd = s20_stream_accept(lfd);
    if (fd < 0) {
      if (errno != EINTR && errno != ECONNABORTED) usleep(100000);
      continue;
    }
    int old = atomic_exchange(&reader, fd);
    if (old >= 0) close(old);
    say("sensor stream: reader connected");
  }
  return NULL;
}

static void stream_put(const ASensorEvent *ev, int gyro_uncal) {
  int fd = atomic_load(&reader);
  if (fd < 0) return;
  s20_event e = {.type = ev->type, .reserved = 0, .timestamp = ev->timestamp};
  memcpy(e.v, ev->data, sizeof(e.v));
  if (gyro_uncal) memcpy(e.bias, ev->data + 3, sizeof(e.bias));  // uncalibrated gyroscope: x y z, then the bias
  int r = s20_stream_send(fd, &e);
  if (r > 0) {
    atomic_fetch_add(&stream_dropped, 1);
  } else if (r < 0) {
    int expected = fd;
    if (atomic_compare_exchange_strong(&reader, &expected, -1)) {
      close(fd);
      say("sensor stream: reader gone");
    }
  }
}

static void say(const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  printf("[s20imu] ");
  vprintf(fmt, ap);
  printf("\n");
  fflush(stdout);
  va_end(ap);
}

static const ASensor *sensor(ASensorManager *mgr, int type, const char *what, int period_us) {
  const ASensor *s = ASensorManager_getDefaultSensor(mgr, type);
  if (s) {
    say("%s: %s (%s) type %d, min period %d us, fifo %d", what, ASensor_getName(s), ASensor_getVendor(s),
        ASensor_getType(s), ASensor_getMinDelay(s), ASensor_getFifoMaxEventCount(s));
    if (ASensor_getMinDelay(s) > period_us) say("%s: %d us asked, it gives %d us at most", what, period_us, ASensor_getMinDelay(s));
  }
  return s;
}

int main(int argc, char **argv) {
  const char *path = argc > 1 ? argv[1] : "/data/s20pilot/share/imu.ring";
  int period_us = argc > 2 ? atoi(argv[2]) : 9615;  // 104 Hz, openpilot's sensor rate
  const char *package = argc > 3 ? argv[3] : "com.android.shell";
  if (period_us <= 0) period_us = 9615;

  struct sigaction sa;
  memset(&sa, 0, sizeof(sa));
  sa.sa_handler = on_signal;
  sigaction(SIGTERM, &sa, NULL);
  sigaction(SIGINT, &sa, NULL);
  signal(SIGHUP, SIG_IGN);
  signal(SIGPIPE, SIG_IGN);

  ASensorManager *mgr = ASensorManager_getInstanceForPackage(package);
  if (!mgr) {
    say("no sensor manager");
    return 1;
  }
  const ASensor *acc = sensor(mgr, ASENSOR_TYPE_ACCELEROMETER, "accelerometer", period_us);
  const ASensor *gyro = sensor(mgr, ASENSOR_TYPE_GYROSCOPE_UNCALIBRATED, "gyroscope", period_us);
  if (!gyro) gyro = sensor(mgr, ASENSOR_TYPE_GYROSCOPE, "gyroscope", period_us);
  if (!acc || !gyro) {
    say("accelerometer %s, gyroscope %s: stopping", acc ? "found" : "missing", gyro ? "found" : "missing");
    return 1;
  }
  int gyro_type = ASensor_getType(gyro);

  ALooper *looper = ALooper_prepare(ALOOPER_PREPARE_ALLOW_NON_CALLBACKS);
  ASensorEventQueue *q = ASensorManager_createEventQueue(mgr, looper, LOOPER_ID, NULL, NULL);
  if (!q) {
    say("no sensor event queue");
    return 1;
  }

  s20_ring ring = {0};
  if (s20_ring_open(&ring, path) != 0) {
    say("%s: %s", path, strerror(errno));
    return 1;
  }

  // no batching (0): each reading as soon as the sensor has it
  if (ASensorEventQueue_registerSensor(q, acc, period_us, 0) != 0 || ASensorEventQueue_registerSensor(q, gyro, period_us, 0) != 0) {
    say("the sensor service refused the sensors");
    return 1;
  }

  // the reading thread at a low realtime priority: it only waits for readings and copies them (a few us each)
  struct sched_param sp = {.sched_priority = 2};
  if (sched_setscheduler(0, SCHED_FIFO, &sp) == 0) {
    say("realtime priority (SCHED_FIFO %d)", sp.sched_priority);
  } else {
    setpriority(PRIO_PROCESS, 0, -19);
    say("no realtime priority (%s), nice -19", strerror(errno));
  }
  // the sensor stream (the phone ROM's way); without it the ring alone, as before
  static int lfd;
  lfd = s20_stream_listen(S20_STREAM_NAME);
  pthread_t accepter;
  if (lfd < 0 || pthread_create(&accepter, NULL, accept_loop, &lfd) != 0) {
    say("sensor stream @%s: %s, the ring only", S20_STREAM_NAME, strerror(errno));
  } else {
    say("sensor stream @%s", S20_STREAM_NAME);
  }
  say("started: %s, %d us, package %s", path, period_us, package);

  ASensorEvent ev[64];
  int64_t t0 = now_ns(CLOCK_MONOTONIC);
  uint64_t n_acc = 0, n_gyro = 0, late = 0;
  int64_t age_max = 0;
  int empty = 0, rc = 0;
  while (!stop) {
    int id = ALooper_pollOnce(500, NULL, NULL, NULL);
    if (id == ALOOPER_POLL_ERROR) {
      say("waiting for readings failed: stopping");
      rc = 2;
      break;
    }
    if (id == LOOPER_ID) {
      ssize_t n, got = 0;
      while ((n = ASensorEventQueue_getEvents(q, ev, 64)) > 0) {
        int64_t now = now_ns(CLOCK_BOOTTIME);
        for (ssize_t i = 0; i < n; i++) {
          if (ev[i].type != ASENSOR_TYPE_ACCELEROMETER && ev[i].type != gyro_type) continue;
          float v[3] = {ev[i].data[0], ev[i].data[1], ev[i].data[2]};
          stream_put(&ev[i], ev[i].type == ASENSOR_TYPE_GYROSCOPE_UNCALIBRATED);
          s20_ring_put(&ring, (uint32_t)ev[i].type, v, ev[i].timestamp);
          if (ev[i].type == ASENSOR_TYPE_ACCELEROMETER) n_acc++;
          else n_gyro++;
          int64_t age = now - ev[i].timestamp;
          if (age > age_max) age_max = age;
          if (age > LATE_NS) late++;
        }
        got += n;
      }
      if (n < 0 && n != -EAGAIN && n != -EWOULDBLOCK) {
        say("reading the sensor queue failed (%zd): stopping", n);
        rc = 2;
        break;
      }
      // woken with nothing to read, again and again: the sensor service's end closed (it restarted)
      empty = got ? 0 : empty + 1;
      if (empty > 1000) {
        say("the sensor service stopped sending: stopping");
        rc = 2;
        break;
      }
    }
    int64_t t = now_ns(CLOCK_MONOTONIC);
    if (t - t0 >= STATS_NS) {
      double s = (t - t0) / 1e9;
      say("imu: accel %.0f Hz, gyro %.0f Hz, oldest reading %.0f ms when it got here, %llu over %lld ms; stream %s, %llu "
          "dropped (reader behind)", n_acc / s, n_gyro / s, age_max / 1e6, (unsigned long long)late, LATE_NS / 1000000,
          atomic_load(&reader) >= 0 ? "reader on" : "no reader", (unsigned long long)atomic_exchange(&stream_dropped, 0));
      t0 = t;
      n_acc = n_gyro = late = 0;
      age_max = 0;
    }
  }
  ASensorEventQueue_disableSensor(q, acc);
  ASensorEventQueue_disableSensor(q, gyro);
  ASensorManager_destroyEventQueue(mgr, q);
  s20_ring_close(&ring);
  say("stopped");
  return rc;
}
