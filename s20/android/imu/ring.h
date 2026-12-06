// imu.ring writer: the layout s20sensord reads (s20/sensord/s20sensord.py ImuRing) and the Java bridge
// (s20/android/src/s20cam/Sensors.java) writes. Little endian.
// Header 64 bytes: u32 magic 'S20I', u32 version 1, u32 record size 32, u32 capacity, u64 records written,
//   u64 accelerometer records, u64 gyroscope records (autostart.sh's IMU watch reads these three).
// Record i at 64 + 32*(i % capacity): u64 seq (i + 1, 0 while being written), u32 Android sensor type,
//   f32 x, f32 y, f32 z (Android sensor frame, m/s^2 or rad/s), i64 timestamp ns (CLOCK_BOOTTIME).
#pragma once

#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "imu.ring is little endian"
#endif

#define S20_RING_MAGIC 0x49303253u  // "S20I"
#define S20_RING_HDR 64u
#define S20_RING_REC 32u
#define S20_RING_CAP 4096u
#define S20_RING_SIZE (S20_RING_HDR + S20_RING_CAP * S20_RING_REC)
#define S20_TYPE_ACCEL 1u

typedef struct {
  uint8_t *base;
  uint64_t n, acc, gyro;
} s20_ring;

static inline void s20_put32(uint8_t *p, uint32_t v) { __atomic_store_n((uint32_t *)p, v, __ATOMIC_RELEASE); }
static inline void s20_put64(uint8_t *p, uint64_t v) { __atomic_store_n((uint64_t *)p, v, __ATOMIC_RELEASE); }

// made anew (counts 0, every record empty), as the Java bridge does at its start: a reader that saw a higher count
// follows from 0. The magic goes in last.
static inline int s20_ring_open(s20_ring *r, const char *path) {
  int fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0644);
  if (fd < 0) return -1;
  if (ftruncate(fd, S20_RING_SIZE) != 0) {
    close(fd);
    return -1;
  }
  fchmod(fd, 0644);  // read by s20sensord in the chroot
  void *p = mmap(NULL, S20_RING_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
  close(fd);
  if (p == MAP_FAILED) return -1;
  r->base = (uint8_t *)p;
  r->n = r->acc = r->gyro = 0;
  s20_put32(r->base, 0);
  for (uint32_t i = 0; i < S20_RING_CAP; i++) s20_put64(r->base + S20_RING_HDR + i * S20_RING_REC, 0);
  s20_put64(r->base + 16, 0);
  s20_put64(r->base + 24, 0);
  s20_put64(r->base + 32, 0);
  s20_put32(r->base + 4, 1);
  s20_put32(r->base + 8, S20_RING_REC);
  s20_put32(r->base + 12, S20_RING_CAP);
  s20_put32(r->base, S20_RING_MAGIC);
  return 0;
}

// one reading: its seq is 0 while the record is written, then the record's number (a reader skips a record whose seq
// is not the one it expects), then the counts
static inline void s20_ring_put(s20_ring *r, uint32_t type, const float v[3], int64_t ts_ns) {
  uint8_t *rec = r->base + S20_RING_HDR + (r->n % S20_RING_CAP) * S20_RING_REC;
  s20_put64(rec, 0);
  __atomic_thread_fence(__ATOMIC_SEQ_CST);
  memcpy(rec + 8, &type, 4);
  memcpy(rec + 12, v, 12);
  memcpy(rec + 24, &ts_ns, 8);
  s20_put64(rec, r->n + 1);
  s20_put64(r->base + 16, ++r->n);
  if (type == S20_TYPE_ACCEL) s20_put64(r->base + 24, ++r->acc);
  else s20_put64(r->base + 32, ++r->gyro);
}

static inline void s20_ring_close(s20_ring *r) {
  if (r->base) munmap(r->base, S20_RING_SIZE);
  r->base = NULL;
}
