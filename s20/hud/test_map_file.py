"""s20/hud/map_file.py: the road map comes whole or not at all; s20/hud/junctions.py: what is ahead on it"""
import gzip
import hashlib
import math
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from s20.hud import junctions, map_file, marks_link
from s20.hud.road_tiles import File, PMTiles, tile_id

DATA = bytes(range(256)) * 4000
HASH = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def server():
  class Handler(BaseHTTPRequestHandler):
    ends, asked, ranges = None, [], True

    def do_GET(self):
      told = self.headers.get("Range")
      Handler.asked.append(told)
      begin = int(told[6:-1]) if told and Handler.ranges else 0
      self.send_response(206 if begin else 200)
      self.send_header("Content-Length", str(len(DATA) - begin))
      self.end_headers()
      self.wfile.write(DATA[begin:Handler.ends])

    def log_message(self, *_):
      pass
  Handler.asked = []
  it = HTTPServer(("127.0.0.1", 0), Handler)
  threading.Thread(target=it.serve_forever, daemon=True).start()
  yield Handler, f"http://127.0.0.1:{it.server_port}/map"
  it.shutdown()


@pytest.mark.parametrize("ranges", [True, False])
def test_it_goes_on_where_it_was_broken_off(server, tmp_path, monkeypatch, ranges):
  handler, url = server
  monkeypatch.setattr(map_file, "FREE", 0)
  path = tmp_path / "map" / "roads"
  handler.ends, handler.ranges = 300_000, ranges
  with pytest.raises(OSError):
    map_file.fetch(url, len(DATA), HASH, str(path), 1e9)
  assert not path.exists()
  handler.ends = None
  map_file.fetch(url, len(DATA), HASH, str(path), 1e9)
  assert path.read_bytes() == DATA and handler.asked == [None, "bytes=300000-"] and [p.name for p in path.parent.iterdir()] == ["roads"]


def test_another_file_or_no_room_is_no_map(server, tmp_path, monkeypatch):
  _, url = server
  path = tmp_path / "roads"
  monkeypatch.setattr(map_file, "FREE", 1 << 60)
  with pytest.raises(OSError):
    map_file.fetch(url, len(DATA), HASH, str(path), 1e9)
  monkeypatch.setattr(map_file, "FREE", 0)
  with pytest.raises(ValueError):
    map_file.fetch(url, len(DATA), "0" * 64, str(path), 1e9)
  assert not list(tmp_path.iterdir())


def test_the_keeper_asks_only_while_it_is_wanted_and_not_there(monkeypatch):
  started, there = [], [False]
  process = SimpleNamespace(poll=lambda: 0, kill=lambda: None, wait=lambda: None)
  monkeypatch.setattr(map_file.subprocess, "Popen", lambda *_, **__: started.append(1) or process)
  monkeypatch.setattr(map_file, "there", lambda: there[0])
  keeper = map_file.Keeper()
  keeper.keep(False, 1.)
  assert not started
  for now in (2., 3., 4., 40., 64., 65., 66.):
    keeper.keep(True, now)
  assert len(started) == 2  # tried again a minute later, not at once
  there[0] = True
  for now in range(200, 5000, 50):
    keeper.keep(True, float(now))
  assert len(started) == 2


def varint(v):
  out = b""
  while v > 127:
    out, v = out + bytes([v & 127 | 128]), v >> 7
  return out + bytes([v])


def part(number, data):
  return varint(number << 3 | 2) + varint(len(data)) + data


ZOOM, LAT, LON = 15, 36.5, 127.4


def world(lat, lon):
  s, n = math.sin(math.radians(lat)), 1 << ZOOM
  return (lon + 180) / 360 * n, (.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n


@pytest.fixture
def archive(tmp_path):
  """one tile: our road from south to north, a wide one across it 100 m north of the car, a bridge over it at 60 m"""
  x, y = world(LAT, LON)
  tx, ty, size = int(x), int(y), 40075016.686 * math.cos(math.radians(LAT)) / (1 << ZOOM)

  def feature(points, kind, bridge=False):
    at = [(round((x - tx + e / size) * 4096), round((y - ty - n / size) * 4096)) for e, n in points]
    zig = [v for a, b in zip([(0, 0), *at], at, strict=False) for v in (b[0] - a[0], b[1] - a[1])]
    zig = [v << 1 if v >= 0 else (-v << 1) - 1 for v in zig]
    shape = [9, *zig[:2], (len(at) - 1) << 3 | 2, *zig[2:]]
    tags = [0, 0, 1, kind, *([2, 3] if bridge else [])]
    return part(2, part(2, b"".join(map(varint, tags))) + varint(3 << 3) + varint(2) + part(4, b"".join(map(varint, shape))))
  layer = part(1, b"roads") + feature([(0, -90), (0, 180)], 1) + feature([(-90, 100), (0, 100), (90, 100)], 2) + feature([(-90, 60), (90, 60)], 2, True)
  layer += b"".join(part(3, k) for k in (b"kind", b"kind_detail", b"is_bridge"))
  layer += b"".join(part(4, v) for v in (part(1, b"major_road"), part(1, b"tertiary"), part(1, b"secondary"), varint(7 << 3) + varint(1)))
  tile = gzip.compress(part(3, layer))
  root = gzip.compress(b"".join(map(varint, (1, tile_id(ZOOM, tx, ty), 1, len(tile), 1))))
  head = b"PMTiles\x03" + struct.pack("<8Q", 127, len(root), 127, 0, 127, 0, 127 + len(root), len(tile)) + bytes(24) + b"\x01\x02\x02\x01" + bytes([ZOOM, ZOOM])
  path = tmp_path / "roads.pmtiles"
  path.write_bytes(head.ljust(127, b"\0") + root + tile)
  return str(path)


def test_the_road_across_is_ahead_and_the_bridge_is_none(archive):
  roads = junctions.Junctions(PMTiles(File(archive)))
  (s, arms, on), = roads.ahead(LAT, LON, 2.)
  assert abs(s - 100) < 2 and abs(on) < .05 and sorted((round(a, 1), wide, rank) for a, wide, rank in arms) == [(-1.6, 14., 3), (1.6, 14., 3)]
  (s, *_), = roads.ahead(LAT, LON, 180.) or [(None,)]
  assert s is None or s < 0
  assert roads.ahead(LAT, LON, 90.) is None and roads.ahead(LAT + .01, LON, 0.) is None


def test_the_reader_tells_each_look_once(archive, tmp_path):
  def look(reader, at, now):
    out = [reader.told(at, now)]
    if reader.thread is not None:
      reader.thread.join(5)
    return next((v for v in [*out, reader.told(None, now)] if v is not None), None)
  reader = junctions.Reader(archive)
  now = time.monotonic()
  told = look(reader, (LAT, LON, 0., 10., 5.), now)
  assert told["t"] == 5. and abs(told["at"][0][0] - 100) < 2 and reader.told(None, now) is None
  assert look(reader, (LAT, LON, 0., 10., 5.5), now + .5) is None  # not more often than once a second
  assert look(reader, (LAT, LON, 0., 1., 7.), now + 2) is None  # hardly moves
  assert look(junctions.Reader(str(tmp_path / "none")), (LAT, LON, 0., 10., 5.), now) is None
  (tmp_path / "broken").write_bytes(b"no map" * 100)
  assert look(junctions.Reader(str(tmp_path / "broken")), (LAT, LON, 0., 10., 5.), now) is None


def test_only_a_good_fix_says_where_the_car_is():
  def fix(**what):
    g = SimpleNamespace(**{"latitude": LAT, "longitude": LON, "bearingDeg": 10., "speed": 9., "unixTimestampMillis": 99_600., "horizontalAccuracy": 4., **what})
    seen = {"gpsLocationExternal": what.get("seen", True)}
    return SimpleNamespace(seen=seen, logMonoTime={"gpsLocationExternal": 49.8e9}, __getitem__=None, g=g)

  class Sm:
    def __init__(self, **what):
      it = fix(**what)
      self.seen, self.logMonoTime, self.g = it.seen, it.logMonoTime, it.g

    def __getitem__(self, _):
      return self.g
  lat, lon, bearing, speed, t = marks_link.place(Sm(), now=50., wall=100.)
  assert (lat, lon, bearing, speed) == (LAT, LON, 10., 9.) and abs(t - 49.6) < 1e-6  # by its own clock
  assert abs(marks_link.place(Sm(unixTimestampMillis=0.), now=50., wall=100.)[4] - 49.8) < 1e-6  # which may be wrong
  for what in ({"seen": False}, {"horizontalAccuracy": 40.}, {"horizontalAccuracy": 0.}, {"latitude": 0.}, {"bearingDeg": math.nan}):
    assert marks_link.place(Sm(**what), now=50., wall=100.) is None
  assert marks_link.place(Sm(), now=60., wall=110.) is None
