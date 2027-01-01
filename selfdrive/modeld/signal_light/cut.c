// The part of a camera picture that another camera would show, at that camera's size: each new pixel is the mean of what it covers.
// Used through ctypes (cut.py). No state, no allocation.
#include <stdint.h>

enum { TAPS = 3 };  // old pixels for a new one; cut.py makes the tables

// src: one plane, its rows stride bytes apart, channels interleaved bytes. For each new row and column the first of its TAPS old ones and
// their weights, which add up to 256. line: room for one row, width * channels numbers
void cut_plane(const uint8_t *src, int stride, int width, int channels, const int32_t *row, const uint16_t *row_weight, int rows,
               const int32_t *column, const uint16_t *column_weight, int columns, uint16_t *line, uint8_t *out) {
  const int n = width * channels;
  for (int y = 0; y < rows; y++) {
    const int32_t *r = row + TAPS * y;
    const uint16_t *w = row_weight + TAPS * y;
    const uint8_t *a = src + (long)stride * r[0], *b = src + (long)stride * r[1], *c = src + (long)stride * r[2];
    const uint16_t wa = w[0], wb = w[1], wc = w[2];
    for (int x = 0; x < n; x++) {
      line[x] = (uint16_t)(a[x] * wa + b[x] * wb + c[x] * wc);  // 255 * 256 at most
    }
    const int32_t *k = column;
    const uint16_t *v = column_weight;
    for (int x = 0; x < columns; x++, k += TAPS, v += TAPS) {
      for (int i = 0; i < channels; i++) {
        const uint32_t sum = (uint32_t)line[k[0] * channels + i] * v[0] + (uint32_t)line[k[1] * channels + i] * v[1] +
                             (uint32_t)line[k[2] * channels + i] * v[2];
        *out++ = (uint8_t)((sum + 32768) >> 16);
      }
    }
  }
}
