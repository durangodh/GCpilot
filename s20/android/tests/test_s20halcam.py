"""
s20halcam (s20/android/cam, the native camera HAL bridge): its arithmetic is the Java bridge's, number for number.
plan.h, nightae.h and metadata.h built for this machine (-ffp-contract=off, as build.sh) answer the same commands as
the Java classes (test/s20cam/NativeCheck.java: Plan.solve, hal.NightAe, hal.Metadata) on random cameras, exposures
and metadata; cam_info (the HAL's static metadata -> the camera's numbers, Java: CameraCharacteristics) against what
the camera service gives; and the committed arm64 binary, built again from the sources as they are now.
Needs g++, and javac / java with android.jar (ANDROID_JAR) for the Java side.
"""
import hashlib
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ANDROID = os.path.join(HERE, "..")
CAM = os.path.join(ANDROID, "cam")
BIN = os.path.join(CAM, "s20halcam")
ANDROID_JAR = os.getenv("ANDROID_JAR", "/tmp/claude-0/sdk/android-35/android.jar")
SOURCES = ("halcam.cc", "shim.cc", "shim.h", "metadata.h", "nightae.h", "plan.h", "include/android/binder_stability.h")

DRIVER = r"""
#include <cstdio>
#include <iostream>
#include <sstream>
#include <string>
#include "metadata.h"
#include "nightae.h"
#include "plan.h"
using namespace s20;

static std::string hex(const std::vector<uint8_t>& b) {
  static const char* d = "0123456789abcdef";
  std::string s;
  for (uint8_t x : b) { s += d[x >> 4]; s += d[x & 15]; }
  return s;
}
static std::vector<uint8_t> unhex(const std::string& s) {
  std::vector<uint8_t> b(s.size() / 2);
  for (size_t i = 0; i < b.size(); i++) b[i] = (uint8_t)std::stoi(s.substr(2 * i, 2), nullptr, 16);
  return b;
}
static float fbits(long long v) { int32_t i = (int32_t)v; float f; memcpy(&f, &i, 4); return f; }
static long long bitsf(float f) { int32_t i; memcpy(&i, &f, 4); return i; }

int main() {
  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream in(line);
    std::string cmd;
    in >> cmd;
    std::ostringstream out;
    out << cmd;
    if (cmd == "plan") {
      long long al, at, aw, ah, fx, cx, cy, ow, oh, want, scale, tcx, tcy, n;
      in >> al >> at >> aw >> ah >> fx >> cx >> cy >> ow >> oh >> want >> scale >> tcx >> tcy >> n;
      CamInfo c;
      c.act_left = al; c.act_top = at; c.act_w = aw; c.act_h = ah;
      c.fx = fbits(fx); c.cx = fbits(cx); c.cy = fbits(cy);
      for (long long i = 0; i < n; i++) { int w, h; in >> w >> h; c.sizes.emplace_back(w, h); }
      Plan p = make_plan("0", c, ow, oh, fbits(want), fbits(scale), fbits(tcx), fbits(tcy));
      if (!p.ok) out << " none";
      else out << " " << p.cap_w << " " << p.cap_h << " " << p.crop_l << " " << p.crop_t << " " << p.crop_r << " "
               << p.crop_b << " " << p.off_x << " " << p.off_y << " " << p.cut_x << " " << p.cut_y << " " << p.cut_w
               << " " << p.cut_h << " " << bitsf(p.focal);
    } else if (cmd == "night") {
      int lo, hi, n;
      long long step;
      in >> lo >> hi >> step >> n;
      double s;
      memcpy(&s, &step, 8);
      NightAe ae(lo, hi, s);
      for (int i = 0; i < n; i++) {
        long long exp;
        int iso;
        in >> exp >> iso;
        bool changed = ae.update(exp, iso);
        double night = ae.night();
        long long nb;
        memcpy(&nb, &night, 8);
        out << " " << (changed ? 1 : 0) << " " << ae.compensation() << " " << (ae.noise_reduction_off() ? 1 : 0) << " " << nb;
      }
    } else if (cmd == "meta") {
      Metadata m;
      std::string op;
      while (in >> op) {
        long long tag;
        in >> tag;
        if (op == "b") { int v; in >> v; m.set_byte(tag, v); }
        else if (op == "l") { long long v; in >> v; m.set_int64(tag, v); }
        else if (op == "f") { long long v; in >> v; m.set_float(tag, fbits(v)); }
        else {
          int n;
          in >> n;
          std::vector<uint8_t> d(4 * n);
          for (int i = 0; i < n; i++) { int32_t v; in >> v; memcpy(d.data() + 4 * i, &v, 4); }
          m.set(tag, TYPE_INT32, d);
        }
      }
      auto b = m.to_bytes();
      out << " " << hex(b) << " " << hex(Metadata::parse(b).to_bytes());
    } else if (cmd == "parse") {
      std::string h;
      in >> h;
      out << " " << hex(Metadata::parse(unhex(h)).to_bytes());
    } else if (cmd == "caminfo") {
      std::string h, err;
      in >> h;
      CamInfo c;
      if (!cam_info(Metadata::parse(unhex(h)), &c, &err)) out << " err " << err;
      else {
        out << " " << c.act_left << " " << c.act_top << " " << c.act_w << " " << c.act_h << " " << bitsf(c.fx) << " "
            << bitsf(c.cx) << " " << bitsf(c.cy) << " " << c.sizes.size();
        for (auto& s : c.sizes) out << " " << s.first << " " << s.second;
      }
    }
    std::cout << out.str() << "\n";
  }
  return 0;
}
"""


def fbits(x):
  return struct.unpack("<i", struct.pack("<f", x))[0]


def f32(x):
  return struct.unpack("<f", struct.pack("<f", x))[0]


def dbits(x):
  return struct.unpack("<q", struct.pack("<d", x))[0]


def bits_d(v):
  return struct.unpack("<d", struct.pack("<q", v))[0]


def blob(entries, vendor=-1, spare_entries=0, spare_data=0, reverse_data=False):
  """a camera_metadata_t blob as AOSP writes it: entries [(tag, type, bytes)], with room left over (capacity) and
  the data area filled in any order, which the bridges must read the same"""
  sizes = {0: 1, 1: 4, 2: 4, 3: 8, 4: 8, 5: 8}
  n = len(entries)
  cap = n + spare_entries
  big = [i for i, (_, _, d) in enumerate(entries) if len(d) > 4]
  order = list(reversed(big)) if reverse_data else big
  offs, off = {}, 0
  for i in order:
    offs[i] = off
    off += (len(entries[i][2]) + 7) // 8 * 8
  data_start = (48 + 16 * cap + 7) // 8 * 8
  data_cap = off + spare_data
  size = data_start + data_cap
  b = bytearray(size)
  struct.pack_into("<10Iq", b, 0, size, 1, 0, n, cap, 48, off, data_cap, data_start, 0, vendor)
  for i, (tag, typ, d) in enumerate(entries):
    assert len(d) % sizes[typ] == 0
    p = 48 + 16 * i
    struct.pack_into("<II", b, p, tag, len(d) // sizes[typ])
    if len(d) <= 4:
      b[p + 8:p + 8 + len(d)] = d
    else:
      struct.pack_into("<I", b, p + 8, offs[i])
      b[data_start + offs[i]:data_start + offs[i] + len(d)] = d
    b[p + 12] = typ
  return bytes(b)


def i32s(*v):
  return struct.pack(f"<{len(v)}i", *v)


def f32s(*v):
  return struct.pack(f"<{len(v)}f", *v)


def i64s(*v):
  return struct.pack(f"<{len(v)}q", *v)


class Bridges:
  """the C++ driver and the Java NativeCheck, each built once"""
  tmp = exe = classes = None

  @classmethod
  def dir(cls):
    if cls.tmp is None:
      cls.tmp = tempfile.TemporaryDirectory()
    return cls.tmp.name

  @classmethod
  def build_cpp(cls):
    if cls.exe is None:
      src = os.path.join(cls.dir(), "driver.cc")
      with open(src, "w") as f:
        f.write(DRIVER)
      exe = os.path.join(cls.dir(), "driver")
      subprocess.run(["g++", "-std=c++17", "-O2", "-ffp-contract=off", "-Wall", "-Wextra", "-Werror", "-I", CAM, "-o", exe, src],
                     check=True)
      cls.exe = exe

  @classmethod
  def build_java(cls):
    if cls.classes is None:
      classes = os.path.join(cls.dir(), "classes")
      subprocess.run(["javac", "--release", "17", "-nowarn", "-cp", ANDROID_JAR, "-sourcepath", os.path.join(ANDROID, "src"),
                      "-d", classes, os.path.join(ANDROID, "test", "s20cam", "NativeCheck.java")], check=True, capture_output=True)
      cls.classes = classes

  @classmethod
  def cpp(cls, lines):
    text = "".join(line + "\n" for line in lines)
    return subprocess.run([cls.exe], input=text, capture_output=True, text=True, check=True).stdout.splitlines()

  @classmethod
  def run(cls, lines):
    """the C++ answers and the Java answers"""
    text = "".join(line + "\n" for line in lines)
    java = subprocess.run(["java", "-cp", cls.classes + os.pathsep + ANDROID_JAR, "s20cam.NativeCheck"], input=text,
                          capture_output=True, text=True, check=True).stdout.splitlines()
    return cls.cpp(lines), java


SIZES = [(4032, 3024), (4000, 3000), (3840, 2160), (3264, 2448), (2880, 2160), (2560, 1440), (2304, 1728), (1920, 1440),
         (1920, 1080), (1600, 1200), (1440, 1080), (1280, 960), (1280, 720), (1024, 768), (800, 600), (640, 480),
         (1928, 1208), (2944, 2208), (1088, 1088), (720, 480), (320, 240)]


def plan_case(rnd):
  aw = rnd.randrange(2000, 6000, 2)
  ah = int(aw * rnd.choice((0.75, 0.5625, 0.75, 1.0))) // 2 * 2
  fx = f32(aw * rnd.uniform(0.25, 1.3))
  cx, cy = f32(aw / 2 + rnd.uniform(-60, 60)), f32(ah / 2 + rnd.uniform(-60, 60))
  if rnd.random() < 0.1:
    cx, cy = f32(aw / 2), f32(ah / 2)
  sizes = rnd.sample(SIZES, rnd.randint(1, len(SIZES)))
  if rnd.random() < 0.3:
    sizes.append((rnd.randrange(200, 4000), rnd.randrange(200, 3000)))  # odd ones are left out
  if rnd.random() < 0.2:
    sizes.append(sizes[0])  # listed twice
  ow, oh = rnd.choice(((1928, 1208), (1928, 1208), (1344, 760), (1280, 720), (964, 604)))
  want = f32(rnd.choice((2648.0, 567.0, 608.0, rnd.uniform(300, 3500))))
  scale = f32(1.0 if rnd.random() < 0.5 else rnd.uniform(0.9, 1.1))
  tcx, tcy = f32(ow / 2 + rnd.uniform(-40, 40)), f32(oh / 2 + rnd.uniform(-40, 40))
  if rnd.random() < 0.3:
    tcx, tcy = f32(ow / 2), f32(oh / 2)
  words = [rnd.randrange(0, 20, 2), rnd.randrange(0, 20, 2), aw, ah, fbits(fx), fbits(cx), fbits(cy), ow, oh, fbits(want),
           fbits(scale), fbits(tcx), fbits(tcy), len(sizes)] + [x for s in sizes for x in s]
  return "plan " + " ".join(map(str, words))


@unittest.skipUnless(shutil.which("g++") and shutil.which("javac") and os.path.exists(ANDROID_JAR),
                     "needs g++, javac and android.jar")
class TestSameAsJava(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    Bridges.build_cpp()
    Bridges.build_java()

  def test_plan(self):
    rnd = random.Random(20261206)
    lines = [plan_case(rnd) for _ in range(1500)]
    # the S20 FE's cameras as the Java bridge logged them, and a camera whose sizes all exceed twice the frame
    lines.append("plan 0 0 4032 3024 %d %d %d 1928 1208 %d %d %d %d 3 4032 3024 1920 1440 1920 1080" % (
      fbits(3310.6), fbits(2016.3), fbits(1508.9), fbits(2648.0), fbits(1.0), fbits(964.0), fbits(604.0)))
    lines.append("plan 8 8 4000 3000 %d %d %d 1928 1208 %d %d %d %d 2 4000 3000 8000 6000" % (
      fbits(1500.0), fbits(2000.0), fbits(1500.0), fbits(2648.0), fbits(1.0), fbits(964.0), fbits(604.0)))
    cpp, java = Bridges.run(lines)
    self.assertEqual(len(cpp), len(lines))
    self.assertEqual(java[-1], "plan none")
    for line, c, j in zip(lines, cpp, java, strict=True):
      self.assertEqual(c, j, line)
    self.assertGreater(sum(1 for j in java if j != "plan none"), 1000)

  def test_night(self):
    rnd = random.Random(7)
    lines = []
    for comp in ((-12, 12, 1 / 6), (-24, 24, 1 / 12), (-4, 4, 0.5), (0, 0, 0.0), (-12, 0, 1 / 3)):
      for _ in range(6):
        light, words = rnd.uniform(0.0003, 0.6), []
        for _ in range(400):
          light = min(1.0, max(0.0001, light * rnd.uniform(0.9, 1.11)))
          exp = min(33_000_000, int(light * 1e9 * rnd.uniform(0.5, 1)))
          iso = max(50, int(light * 100 / (exp / 1e9))) if exp > 0 else 100
          if rnd.random() < 0.02:
            exp, iso = rnd.choice(((0, 100), (1000, 0)))  # results without exposure numbers
          words += [exp, iso]
        lines.append("night %d %d %d %d " % (comp[0], comp[1], dbits(comp[2]), 400) + " ".join(map(str, words)))
    cpp, java = Bridges.run(lines)
    changes = 0
    for line, c, j in zip(lines, cpp, java, strict=True):
      c, j = c.split()[1:], j.split()[1:]
      self.assertEqual(len(c), len(j))
      for i in range(0, len(c), 4):
        self.assertEqual(c[i:i + 3], j[i:i + 3], "result %d of %s" % (i // 4, line[:40]))
        self.assertAlmostEqual(bits_d(int(c[i + 3])), bits_d(int(j[i + 3])), places=12)
        changes += c[i] == "1"
    self.assertGreater(changes, 20)

  def test_metadata(self):
    rnd = random.Random(3)
    tags = [0x10000, 0x10001, 0x10005, 0x1000f, 0x30000, 0x80003, 0xa0000, 0xd0000, 0xe0000, 0xe0001, 0x110000, 0x80000000]
    lines = ["meta"]
    for _ in range(300):
      ops = []
      for _ in range(rnd.randint(1, 14)):  # tags set again keep their place
        tag, op = rnd.choice(tags), rnd.choice("bilf")
        if op == "b":
          ops.append("b %d %d" % (tag, rnd.randrange(256)))
        elif op == "l":
          ops.append("l %d %d" % (tag, rnd.randrange(-2**63, 2**63)))
        elif op == "f":
          ops.append("f %d %d" % (tag, fbits(rnd.uniform(-1e6, 1e6))))
        else:
          v = [rnd.randrange(-2**31, 2**31) for _ in range(rnd.randint(0, 6))]
          ops.append("i %d %d %s" % (tag, len(v), " ".join(map(str, v))))
      lines.append("meta " + " ".join(ops))
    cpp, java = Bridges.run(lines)
    for line, c, j in zip(lines, cpp, java, strict=True):
      self.assertEqual(c, j, line)
      _, out, again = c.split(" ")
      self.assertEqual(out, again)  # read back the same

  def test_parse_what_a_hal_sends(self):
    # spare capacity, the data area in another order, a vendor id: read the same, written back the same
    rnd = random.Random(11)
    lines = []
    for _ in range(100):
      entries = []
      for _ in range(rnd.randint(0, 10)):
        typ = rnd.choice((0, 1, 2, 3))
        n = rnd.randint(1, 9)
        d = bytes(rnd.randrange(256) for _ in range(n * (1, 4, 4, 8)[typ]))
        if typ == 2:
          d = f32s(*[rnd.uniform(-100, 100) for _ in range(n)])
        entries.append((rnd.randrange(0x10000, 0x200000), typ, d))
      b = blob(entries, vendor=rnd.choice((-1, 0x1234)), spare_entries=rnd.randint(0, 5), spare_data=8 * rnd.randint(0, 5),
               reverse_data=rnd.random() < 0.5)
      lines.append("parse " + b.hex())
    cpp, java = Bridges.run(lines)
    for line, c, j in zip(lines, cpp, java, strict=True):
      self.assertEqual(c, j)


@unittest.skipUnless(shutil.which("g++"), "needs g++")
class TestCamInfo(unittest.TestCase):
  """the camera's numbers from the HAL's static metadata, as the camera service gives them to the Java bridge"""

  @classmethod
  def setUpClass(cls):
    Bridges.build_cpp()

  def info(self, entries):
    out = Bridges.cpp(["caminfo " + blob(entries).hex()])[0].split(" ", 1)[1]
    if out.startswith("err "):
      return out[4:]
    w = list(map(int, out.split()))
    fl = [struct.unpack("<f", struct.pack("<i", x))[0] for x in w[4:7]]
    n = w[7]
    return w[:4], fl, [tuple(w[8 + 2 * i:10 + 2 * i]) for i in range(n)]

  CONFIGS = (0xd000a, 1, i32s(0x23, 4032, 3024, 0, 0x23, 1920, 1080, 0, 0x21, 4032, 3024, 0, 0x23, 640, 480, 1,
                              0x23, 1920, 1440, 0, 0x22, 1920, 1080, 0))

  def test_calibration(self):
    act = (0xf0000, 1, i32s(8, 4, 4032, 3024))
    k = (0x8000a, 2, f32s(3310.5, 3311.0, 2010.25, 1500.75, 0.0))
    self.assertEqual(self.info([act, k, self.CONFIGS]),
                     ([8, 4, 4032, 3024], [3310.5, 2010.25, 1500.75], [(4032, 3024), (1920, 1080), (1920, 1440)]))

  def test_lens_when_no_calibration(self):
    act = (0xf0000, 1, i32s(0, 0, 4000, 3000))
    for k in ([], [(0x8000a, 2, f32s(0, 0, 0, 0, 0))]):
      got = self.info([act, (0x90002, 2, f32s(5.4, 7.0)), (0xf0005, 2, f32s(6.4, 4.8)), self.CONFIGS] + k)
      fx = f32(f32(f32(5.4) / f32(6.4)) * 4000)
      self.assertEqual(got[0], [0, 0, 4000, 3000])
      self.assertEqual(got[1], [fx, 2000.0, 1500.0])
    self.assertEqual(self.info([act, self.CONFIGS]), "no calibration, focal length or sensor size")

  def test_slow_sizes_left_out_with_burst_capture(self):
    act = (0xf0000, 1, i32s(0, 0, 4032, 3024))
    k = (0x8000a, 2, f32s(3000, 3000, 2016, 1512, 0))
    durs = (0xd000b, 3, i64s(0x23, 4032, 3024, 66_666_666, 0x23, 1920, 1080, 33_333_333, 0x23, 1920, 1440, 50_000_000))
    burst = (0xc000c, 0, bytes([0, 1, 6]))
    self.assertEqual(self.info([act, k, self.CONFIGS, durs, burst])[2], [(1920, 1080), (1920, 1440)])
    self.assertEqual(self.info([act, k, self.CONFIGS, durs])[2], [(4032, 3024), (1920, 1080), (1920, 1440)])
    self.assertEqual(self.info([act, k, self.CONFIGS, (0xc000c, 0, bytes([0, 1]))])[2], [(4032, 3024), (1920, 1080), (1920, 1440)])

  def test_missing(self):
    k = (0x8000a, 2, f32s(3000, 3000, 2016, 1512, 0))
    self.assertEqual(self.info([k, self.CONFIGS]), "no active array size")
    act = (0xf0000, 1, i32s(0, 0, 4032, 3024))
    self.assertEqual(self.info([act, k]), "no stream configurations")
    self.assertEqual(self.info([act, k, (0xd000a, 1, i32s(0x21, 4032, 3024, 0))]), "no YUV output sizes")


class TestBinary(unittest.TestCase):
  def test_arm64_android_executable(self):
    with open(BIN, "rb") as f:
      elf = f.read()
    self.assertEqual(elf[:4], b"\x7fELF")
    self.assertEqual(elf[4], 2)  # 64-bit
    self.assertEqual(struct.unpack_from("<H", elf, 18)[0], 183)  # AArch64
    self.assertTrue(os.access(BIN, os.X_OK))
    self.assertIn(b"/system/bin/linker64", elf)
    for lib in (b"libbinder_ndk.so", b"libnativewindow.so"):
      self.assertIn(lib, elf)

  def test_built_from_these_sources(self):
    h = hashlib.sha256()
    for name in SOURCES:
      with open(os.path.join(CAM, name), "rb") as f:
        h.update(f.read())
    with open(BIN + ".src.sha256") as f:
      self.assertEqual(f.read().strip(), h.hexdigest(), "sources changed: NDK=... AIDL=... bash s20/android/cam/build.sh")

  def test_same_hal_interfaces_as_the_java_bridge(self):
    with open(os.path.join(ANDROID, "aidl", "gen.sh")) as f:
      java = re.findall(r"--version=(\d+) --hash=(\w+) .*camera/(\w+)", f.read())
    with open(os.path.join(CAM, "build.sh")) as f:
      native = re.findall(r"--version=(\d+) --hash=(\w+) .*camera/(\w+)", f.read())
    self.assertEqual(len(java), 2)
    self.assertEqual(native, java)
    with open(os.path.join(CAM, "build.sh")) as f:
      self.assertIn(" ".join(SOURCES), f.read())

  def test_same_messages_as_the_java_bridge(self):
    with open(os.path.join(ANDROID, "src", "s20cam", "hal", "HalCam.java")) as f:
      java = f.read()
    with open(os.path.join(CAM, "halcam.cc")) as f:
      native = f.read()
    for name in ("MAGIC_FRAME", "MAGIC_RELEASE"):
      self.assertEqual(re.search(name + r" = (0x[0-9a-f]+)", java).group(1), re.search(name + r" = (0x[0-9a-f]+)", native).group(1))
    self.assertIn('"s20cam-hal-" + cam', java)  # the socket the clients connect to
    self.assertIn('"s20cam-hal-" + cam_', native)


if __name__ == "__main__":
  unittest.main()
