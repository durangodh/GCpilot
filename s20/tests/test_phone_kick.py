"""panda firmware s20_phone_kick.h (s20/patches/panda_s20.patch), compiled on this PC with stand-ins for the board: the
red panda's USB 5 V cut for 3 s at 30 s and then every 120 s up to 10 min while no phone has configured the panda,
never while openpilot sends heartbeats, again from the start when the ignition comes on."""
import os, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HEADER = os.path.join(ROOT, "panda", "board", "drivers", "s20_phone_kick.h")

HARNESS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define STM32H7
#define S20_GATEWAY false
#define HW_TYPE_RED_PANDA 7U
typedef struct { int adc; unsigned channel; int sample_time; int oversampling; } adc_signal_t;
#define ADC1 1
#define ADC_CHANNEL_DEFAULT(a, c) {.adc = (a), .channel = (c), .sample_time = 0, .oversampling = 0}
typedef int GPIO_TypeDef;
static GPIO_TypeDef gpiob;
#define GPIOB (&gpiob)
uint8_t hw_type = HW_TYPE_RED_PANDA;
uint32_t uptime_cnt = 0;
bool usb_host_configured = false;
static bool on = true;
static unsigned bad = 0;
void set_gpio_output(GPIO_TypeDef *g, unsigned pin, bool v) { if (g != GPIOB || pin != 14U) bad++; on = v; }
uint16_t adc_get_mV(const adc_signal_t *s) { if (s->channel != 5U) bad++; return on ? 2900U : 30U; }
#include HEADER
// args: seconds, then events "h<t>" host configures at t, "b<t1>-<t2>" heartbeats, "i<t>" ignition from t
int main(int argc, char **argv) {
  unsigned n = (unsigned)atoi(argv[1]);
  long host = -1, hb1 = -1, hb2 = -1, ign = -1;
  for (int i = 2; i < argc; i++) {
    if (argv[i][0] == 'h') host = atol(argv[i] + 1);
    if (argv[i][0] == 'i') ign = atol(argv[i] + 1);
    if (argv[i][0] == 'b') { hb1 = atol(argv[i] + 1); hb2 = atol(strchr(argv[i], '-') + 1); }
  }
  bool was = true;
  uint32_t hb_age = 100;
  for (uint32_t t = 0; t < n; t++) {
    if ((long)t == host) usb_host_configured = true;
    hb_age = ((long)t >= hb1 && (long)t <= hb2) ? 0U : hb_age + 1U;
    s20_phone_kick_tick(ign >= 0 && (long)t >= ign, hb_age);
    if (on != was) printf("%s %u\n", on ? "on" : "off", t);
    was = on;
    uptime_cnt += 1U;
  }
  uint8_t r[16];
  unsigned len = s20_phone_kick_status(r);
  printf("status %u", len);
  for (unsigned i = 0; i < len; i++) printf(" %u", r[i]);
  printf("\nbad %u\n", bad);
  return 0;
}
'''


@unittest.skipUnless(os.path.exists(HEADER), "panda patch not applied (bash s20/apply_patches.sh)")
class TestPhoneKick(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.dir = tempfile.mkdtemp()
    src = os.path.join(cls.dir, "kick.c")
    with open(src, "w") as f:
      f.write(HARNESS)
    cls.exe = os.path.join(cls.dir, "kick")
    subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function", f'-DHEADER="{HEADER}"',
                    "-o", cls.exe, src], check=True)

  def run_kick(self, *args):
    out = subprocess.run([self.exe, *map(str, args)], capture_output=True, text=True, check=True).stdout.split("\n")
    edges = [(w.split()[0], int(w.split()[1])) for w in out if w.startswith(("on ", "off "))]
    status = [int(x) for x in next(w for w in out if w.startswith("status")).split()[2:]]
    self.assertIn("bad 0", out)
    return edges, status

  @staticmethod
  def u16(st, i):
    return st[i] | st[i + 1] << 8

  def test_phone_never_comes(self):
    edges, st = self.run_kick(700)
    cuts = [30, 150, 270, 390, 510]
    self.assertEqual(edges, [e for t in cuts for e in (("off", t), ("on", t + 3))])
    self.assertEqual(st[:3], [1, 5, 3])  # version, cuts, no phone after 10 min
    self.assertEqual(self.u16(st, 4), 0xFFFF)
    self.assertEqual(self.u16(st, 8), 510)
    self.assertEqual((self.u16(st, 10), self.u16(st, 12), self.u16(st, 14)), (2900, 30, 2900))

  def test_phone_up_after_a_cut(self):
    edges, st = self.run_kick(700, "h95")
    self.assertEqual(edges, [("off", 30), ("on", 33)])
    self.assertEqual(st[:3], [1, 1, 2])  # one cut, phone connected
    self.assertEqual(self.u16(st, 4), 95)

  def test_phone_already_up(self):
    edges, st = self.run_kick(700, "h5")
    self.assertEqual(edges, [])
    self.assertEqual(st[:3], [1, 0, 2])

  def test_not_while_openpilot_runs(self):
    edges, _ = self.run_kick(200, "b0-160")
    self.assertEqual(edges, [("off", 170), ("on", 173)])  # due since 30 s, 10 s after the last heartbeat (160)

  def test_ignition_starts_again(self):
    edges, st = self.run_kick(800, "i100")
    starts = [30, 130, 250, 370, 490, 610]  # boot: 30; ignition at 100: 30 s after it, then every 120 s up to 10 min
    self.assertEqual(edges, [e for t in starts for e in (("off", t), ("on", t + 3))])
    self.assertEqual(self.u16(st, 6), 100)
    self.assertEqual(st[1], 5)


if __name__ == "__main__":
  unittest.main()
