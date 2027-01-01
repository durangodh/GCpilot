"""Part of jetson_updater.py: makes the Jetson safe to lose its power once the car is off.

An off-delay relay keeps the Jetson's power for some minutes after the ignition. A minute before it cuts, everything is written and the
disks are made read-only, so the cut harms no file. The Jetson does not power off: without a cut it would not start again by itself when
the car is started in that minute. Then it restarts.

Off until the phone sets it (minutes; 0: off). It counts only after a phone has used the big model since the start, so a Jetson on a desk
stays on, and not during an update."""
import json
import os
import re
import subprocess
import time
from pathlib import Path

MINUTES = (0, 4, 9, 14, 19, 29)  # a minute before the relay: 5, 10, 15, 20, 30
PORTS = (5599, 5601)  # the big model and Parallax
EVERY_S = 2.0
QUIET_MS = 5000   # a phone that drives sends 20 pictures a second
LINK_S = 20.0     # a cable that is up for so long is the car's start, not the phone's power going off
UNCUT_S = 3600.0  # the power should be gone long ago: nothing waits for a phone here
READ_ONLY_S = 15.0
NET = Path('/sys/class/net')
SYSRQ = Path('/proc/sysrq-trigger')
MOUNTS = Path('/proc/mounts')


class Rest:
  """When. step() -> None, "rest" or "restart" """
  def __init__(self, minutes=0):
    self.minutes = minutes
    self.armed = False
    self.gone_at = self.rested_at = None
    self.links = None
    self.came_up = {}  # the links that came up -> when

  def set(self, minutes):
    self.minutes, self.gone_at = minutes, None

  def step(self, now, phone, links, updating):
    """phone: one uses the big model. links: the wired networks that are up; one that comes up is the car's start, before the phone is ready"""
    for link in links - (links if self.links is None else self.links):
      self.came_up[link] = now
    self.came_up = {link: at for link, at in self.came_up.items() if link in links}
    self.links = links
    started = any(now - at >= LINK_S for at in self.came_up.values())
    if started:
      self.came_up = {}
    if self.rested_at is not None:
      return 'restart' if phone or started or now - self.rested_at > UNCUT_S else None
    if not self.minutes:
      self.armed = False
    elif phone:
      self.armed, self.gone_at = True, None
    elif self.armed:
      if self.gone_at is None or started or updating:
        self.gone_at = now
      elif now - self.gone_at >= 60. * self.minutes:
        self.rested_at = now
        return 'rest'
    return None


def wired_links():
  up = set()
  for device in NET.iterdir():
    if (device / 'device').exists() and not any((device / name).exists() for name in ('wireless', 'phy80211')):
      try:
        if (device / 'carrier').read_text().strip() == '1':
          up.add(device.name)
      except OSError:
        pass  # it is down
  return up


def connections(text):
  """ss -Htni -> (address, ms since it last sent) each"""
  found = []
  for line in text.splitlines():
    if line[:1].isspace():
      if found and (last := re.search(r'\blastrcv:(\d+)', line)):
        found[-1] = (found[-1][0], int(last.group(1)))
    elif line.strip():
      found.append((line.split()[-1].rsplit(':', 1)[0].strip('[]').removeprefix('::ffff:'), 0))
  return found


def phone_there():
  """A phone that lost its power leaves its connection open here, so one that says nothing is asked"""
  ports = ' or '.join(f'sport = :{port}' for port in PORTS)
  out = subprocess.run(['ss', '-Htni', 'state', 'established', f'( {ports} )'], capture_output=True, text=True, timeout=5).stdout
  quiet = set()
  for address, last in connections(out):
    if last < QUIET_MS:
      return True
    quiet.add(address)
  return any(answers(address) for address in quiet)


def answers(address):
  try:
    return subprocess.run(['ping', '-n', '-c1', '-W1', address], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
  except (OSError, subprocess.SubprocessError):
    return False


def writable_disks():
  disks = []
  for line in MOUNTS.read_text().splitlines():
    source, where, kind, options = line.split()[:4]
    if source.startswith('/dev/') and kind not in ('squashfs', 'iso9660') and 'rw' in options.split(','):
      disks.append(where)
  return disks


def make_read_only():
  """-> all of them are"""
  os.sync()
  SYSRQ.write_text('s')
  time.sleep(1.)
  SYSRQ.write_text('u')  # the kernel does it while programs still have files open
  end = time.monotonic() + READ_ONLY_S
  while writable_disks():
    if time.monotonic() > end:
      return False
    time.sleep(.5)
  return True


def restart():
  try:
    subprocess.run(['systemctl', 'reboot', '--force', '--force'], timeout=20)
    time.sleep(10.)
  except (OSError, subprocess.SubprocessError):
    pass
  SYSRQ.write_text('b')


class RestGuard:
  """The service's part: keeps the setting, looks every EVERY_S, does it. closed: the last time the car went off this was done (None: unknown)"""
  def __init__(self, path, updating):
    self.path, self.updating = Path(path), updating
    try:
      kept = json.loads(self.path.read_text())
    except (OSError, ValueError):
      kept = {}
    minutes = kept.get('minutes')
    self.rest = Rest(minutes if minutes in MINUTES else 0)
    self.closed = kept.get('closed')
    self.open = False  # what the file says now

  def keep(self, closed):
    new = self.path.with_suffix('.new')
    with open(new, 'w') as f:
      json.dump({'minutes': self.rest.minutes, 'closed': closed}, f)
      f.flush()
      os.fsync(f.fileno())
    new.replace(self.path)
    self.open = closed is False

  def set(self, minutes):
    self.rest.set(minutes)
    self.closed = None
    self.keep(None)

  def status(self):
    return {'minutes': self.rest.minutes, 'closed': self.closed, 'resting': self.rest.rested_at is not None}

  def close(self):
    """the service is ended in order, which says nothing of the relay"""
    if self.open and self.rest.rested_at is None:
      self.keep(self.closed)

  def look(self):
    if not self.rest.minutes and self.rest.rested_at is None:
      self.rest.armed, self.rest.links = False, None
      return
    what = self.rest.step(time.monotonic(), phone_there(), wired_links(), self.updating())
    if self.rest.armed and not self.open and self.rest.rested_at is None:
      self.keep(False)
    if what == 'rest':
      print('the car is off: writing everything, then read-only', flush=True)
      self.keep(True)
      if not make_read_only():
        print('still writable:', writable_disks(), flush=True)
        self.keep(False)
    elif what == 'restart':
      restart()

  def run(self):
    while True:
      try:
        self.look()
      except Exception as e:
        print('rest:', repr(e), flush=True)
      time.sleep(EVERY_S)
