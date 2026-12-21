"""carState has 15 readers onroad on the phone ROM; with driving logs on loggerd is a 16th. msgq evicted every reader
when a 16th joined, again and again, and most carState messages were lost (commIssue, locationd Temporary Error)."""
import multiprocessing as mp
import time

import cereal.messaging as messaging

READERS = 18
SECONDS = 2.0
RATE = 100


def _reader(q, start):
  sm = messaging.SubMaster(['carState'])
  start.wait()
  t0 = time.monotonic()
  n = 0
  while time.monotonic() - t0 < SECONDS:
    sm.update(100)
    n += sm.updated['carState']
  q.put(n)


def test_eighteen_readers_get_every_message():
  ctx = mp.get_context('fork')
  q, start = ctx.Queue(), ctx.Event()
  procs = [ctx.Process(target=_reader, args=(q, start)) for _ in range(READERS)]
  for p in procs:
    p.start()
  pm = messaging.PubMaster(['carState'])
  time.sleep(1.0)
  start.set()
  t0 = time.monotonic()
  while time.monotonic() - t0 < SECONDS + 0.3:
    pm.send('carState', messaging.new_message('carState'))
    time.sleep(1 / RATE)
  got = [q.get(timeout=10) for _ in procs]
  for p in procs:
    p.join(10)
  # with the old limit of 15 each reader got about 15 % of the messages
  assert min(got) > 0.8 * SECONDS * RATE, got
