// The sensor stream, as the phone ROM's sensor bridge sends it: an abstract unix socket (@s20-sensors) that pushes each
// reading the moment the sensor service hands it over, so s20sensord publishes it at once (blocking read) instead of
// finding it in imu.ring at its next poll. One reader at a time: a new connection replaces the old one.
// On connect: u32 magic 'S20S', u32 version 1. Then one 40-byte event per reading: i32 Android sensor type, i32 0,
// i64 timestamp ns (CLOCK_BOOTTIME), f32 v[3] (Android sensor frame), f32 bias[3] (uncalibrated gyroscope, else 0).
// Little endian. s20/sensord/s20sensord.py reads it.
#pragma once

#include <errno.h>
#include <poll.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define S20_STREAM_NAME "s20-sensors"
#define S20_STREAM_MAGIC 0x53303253u  // "S20S"
#define S20_STREAM_VERSION 1u

typedef struct __attribute__((packed)) {
  int32_t type;
  int32_t reserved;
  int64_t timestamp;
  float v[3];
  float bias[3];
} s20_event;

_Static_assert(sizeof(s20_event) == 40, "s20_event is 40 bytes");

static inline socklen_t s20_stream_addr(struct sockaddr_un *a, const char *name) {
  memset(a, 0, sizeof(*a));
  a->sun_family = AF_UNIX;
  size_t n = strlen(name);
  if (n > sizeof(a->sun_path) - 1) n = sizeof(a->sun_path) - 1;
  memcpy(a->sun_path + 1, name, n);  // sun_path[0] 0: abstract (no file, shared with the chroot)
  return (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + n);
}

// the listening socket, or -1
static inline int s20_stream_listen(const char *name) {
  int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  if (fd < 0) return -1;
  struct sockaddr_un a;
  socklen_t len = s20_stream_addr(&a, name);
  if (bind(fd, (struct sockaddr *)&a, len) != 0 || listen(fd, 1) != 0) {
    close(fd);
    return -1;
  }
  return fd;
}

// the next reader with the header sent, or -1
static inline int s20_stream_accept(int lfd) {
  int fd = accept4(lfd, NULL, NULL, SOCK_CLOEXEC);
  if (fd < 0) return -1;
  uint32_t hdr[2] = {S20_STREAM_MAGIC, S20_STREAM_VERSION};
  if (send(fd, hdr, sizeof(hdr), MSG_NOSIGNAL) != (ssize_t)sizeof(hdr)) {
    close(fd);
    return -1;
  }
  return fd;
}

// one event to the reader: 0 sent, 1 dropped (the reader is behind, its buffer full), -1 the reader is gone.
// A part sent is finished (at most 50 ms), so the events never come apart.
static inline int s20_stream_send(int fd, const s20_event *e) {
  ssize_t n = send(fd, e, sizeof(*e), MSG_DONTWAIT | MSG_NOSIGNAL);
  if (n == (ssize_t)sizeof(*e)) return 0;
  if (n < 0) return (errno == EAGAIN || errno == EWOULDBLOCK) ? 1 : -1;
  const uint8_t *p = (const uint8_t *)e + n;
  size_t left = sizeof(*e) - (size_t)n;
  while (left > 0) {
    struct pollfd pfd = {.fd = fd, .events = POLLOUT};
    if (poll(&pfd, 1, 50) <= 0) return -1;
    n = send(fd, p, left, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK) return -1;
    if (n > 0) {
      p += n;
      left -= (size_t)n;
    }
  }
  return 0;
}
