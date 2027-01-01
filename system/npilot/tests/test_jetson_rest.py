"""What the Jetson does once the car is off (s20/jetson/jetson_rest.py), before an off-delay relay cuts its power"""
import json
from types import SimpleNamespace

import pytest

from s20.jetson import jetson_rest
from s20.jetson.jetson_rest import Rest, RestGuard, connections

WIRED = {'enP8p1s0'}


def drive(rest, seconds, start=0., phone=False, links=frozenset(), updating=False):
  """-> [(time, what)]"""
  told = []
  for i in range(int(seconds / 2)):
    now = start + 2. * i
    what = rest.step(now, phone, set(links), updating)
    if what:
      told.append((now, what))
  return told


def test_the_car_goes_off():
  rest = Rest(4)
  assert drive(rest, 600, phone=True, links=WIRED) == []
  (at, what), = drive(rest, 300, start=600)
  assert what == 'rest' and 840 <= at <= 844


def test_the_car_starts_again_before_it():
  rest = Rest(4)
  drive(rest, 60, phone=True, links=WIRED)
  assert drive(rest, 220, start=60) == []
  assert drive(rest, 100, start=280, links=WIRED) == []  # the cable is up at once, the phone needs a minute and more
  assert drive(rest, 600, start=380, phone=True, links=WIRED) == []


@pytest.mark.parametrize('back', [dict(links=WIRED), dict(phone=True)])
def test_the_car_starts_again_after_it(back):
  rest = Rest(4)
  drive(rest, 60, phone=True, links=WIRED)
  drive(rest, 250, start=60)
  assert rest.rested_at is not None
  (at, what), = drive(rest, 30, start=312, **back)[:1]
  assert what == 'restart' and at <= 334


def test_no_relay_cuts_it():
  """or one that is set to much longer: it stays safe until then"""
  rest = Rest(4)
  drive(rest, 60, phone=True)
  drive(rest, 250, start=60)
  assert drive(rest, 3500, start=310) == [] and drive(rest, 120, start=3810)[0][1] == 'restart'


@pytest.mark.parametrize('at', [100, 320])
def test_the_phone_loses_its_power_with_a_flicker(at):
  """the door is opened: the hub's power blinks, and ends some seconds later. That is no start"""
  rest = Rest(4)
  told = drive(rest, 60, phone=True, links=WIRED)
  told += drive(rest, at - 60, start=60, links=WIRED) + drive(rest, 4, start=at) + drive(rest, 10, start=at + 4, links=WIRED)
  told += drive(rest, 400, start=at + 14)
  assert [what for _, what in told] == ['rest'] and told[0][0] <= 304


def test_a_jetson_without_a_phone_stays_on():
  assert drive(Rest(4), 3600, links=WIRED) == []


def test_off_until_it_is_set():
  rest = Rest()
  drive(rest, 60, phone=True)
  assert drive(rest, 3600, start=60) == []


def test_not_during_an_update():
  rest = Rest(4)
  drive(rest, 60, phone=True)
  assert drive(rest, 1200, start=60, updating=True) == []
  assert drive(rest, 300, start=1260)[0][0] >= 1498


def test_a_hub_that_keeps_its_power():
  """the cable stays up with the car off"""
  rest = Rest(4)
  drive(rest, 60, phone=True, links=WIRED)
  assert drive(rest, 300, start=60, links=WIRED)[0][1] == 'rest'


SS = """0      0      [::ffff:192.168.60.2]:5599 [::ffff:192.168.60.1]:41000
\t cubic wscale:7,7 rto:204 lastsnd:40 lastrcv:44 lastack:40 pacing_rate 1Gbps
0      24     192.168.60.2:5601   192.168.77.9:42000
\t cubic rto:120000 lastsnd:90000 lastrcv:91000
"""


def test_the_connections():
  assert connections(SS) == [('192.168.60.1', 44), ('192.168.77.9', 91000)] and connections('') == []


@pytest.mark.parametrize('last, answers, there', [(44, False, True), (90000, False, False), (90000, True, True)])
def test_a_phone_that_lost_its_power_is_not_there(monkeypatch, last, answers, there):
  text = SS.split('\n0      24')[0].replace('lastrcv:44', f'lastrcv:{last}')
  monkeypatch.setattr(jetson_rest.subprocess, 'run', lambda command, **kw: SimpleNamespace(stdout=text, returncode=0 if answers else 1))
  assert jetson_rest.phone_there() is there


@pytest.fixture
def guard(tmp_path, monkeypatch):
  done = []
  box = SimpleNamespace(path=tmp_path / 'rest.json', done=done, phone=True, now=0.)
  monkeypatch.setattr(jetson_rest, 'phone_there', lambda: box.phone)
  monkeypatch.setattr(jetson_rest, 'wired_links', lambda: set())
  monkeypatch.setattr(jetson_rest, 'make_read_only', lambda: done.append(json.loads(box.path.read_text())) or True)
  monkeypatch.setattr(jetson_rest, 'restart', lambda: done.append('restart'))
  monkeypatch.setattr(jetson_rest.time, 'monotonic', lambda: box.now)

  def on(seconds):
    for _ in range(int(seconds / 2)):
      box.now += 2.
      box.guard.look()
  box.on, box.boot = on, lambda: setattr(box, 'guard', RestGuard(box.path, lambda: False))
  box.boot()
  return box


def test_it_says_how_the_last_time_went(guard):
  assert guard.guard.status() == {'minutes': 0, 'closed': None, 'resting': False}
  guard.guard.set(4)
  guard.on(60)
  guard.boot()  # the power was cut while it ran
  assert guard.guard.status() == {'minutes': 4, 'closed': False, 'resting': False}
  guard.on(60)
  guard.phone = False
  guard.on(250)
  assert guard.done == [{'minutes': 4, 'closed': True}]  # written before the disks are read-only
  guard.boot()
  assert guard.guard.status()['closed'] is True
  guard.phone = True
  guard.on(60)
  guard.guard.close()  # a restart in order says nothing of it
  guard.boot()
  assert guard.guard.status()['closed'] is True


def test_it_restarts_when_the_phone_is_back(guard):
  guard.guard.set(4)
  guard.on(60)
  guard.phone = False
  guard.on(250)
  guard.phone = True
  guard.on(2)
  assert guard.done[-1] == 'restart'


def test_disks_that_stay_writable_are_told(guard, monkeypatch):
  monkeypatch.setattr(jetson_rest, 'make_read_only', lambda: False)
  guard.guard.set(4)
  guard.on(60)
  guard.phone = False
  guard.on(250)
  guard.boot()
  assert guard.guard.status()['closed'] is False


def test_the_wired_networks(tmp_path, monkeypatch):
  for name, inside, carrier in (('enP8p1s0', 'device', '1'), ('eth1', 'device', '0'), ('wlP1p1s0', 'device phy80211', '1'), ('docker0', '', '1')):
    (tmp_path / name).mkdir()
    for folder in inside.split():
      (tmp_path / name / folder).mkdir()
    (tmp_path / name / 'carrier').write_text(carrier + '\n')
  monkeypatch.setattr(jetson_rest, 'NET', tmp_path)
  assert jetson_rest.wired_links() == {'enP8p1s0'}


def test_a_broken_setting_is_off(guard):
  guard.path.write_text('{"minutes": 2')
  guard.boot()
  assert guard.guard.rest.minutes == 0


def test_the_disks_that_are_written(tmp_path, monkeypatch):
  mounts = tmp_path / 'mounts'
  lines = '/dev/mmcblk0p1 / ext4 rw,relatime 0 0', '/dev/mmcblk0p10 /boot/efi vfat ro 0 0', 'tmpfs /run tmpfs rw 0 0', '/dev/loop0 /snap/x squashfs ro 0 0'
  mounts.write_text('\n'.join(lines))
  monkeypatch.setattr(jetson_rest, 'MOUNTS', mounts)
  assert jetson_rest.writable_disks() == ['/']
