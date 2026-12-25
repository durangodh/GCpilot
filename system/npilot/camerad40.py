"""nPilotOS 4/0 dual camera client, for a ROM with the marker of camera40.py. Both sensors belong to one session.

camerad.py starts this one on such a ROM and keeps its own two bridges on an older one.
The ROM checks the sensor modes before sending the two buffer pools. Publish
the nearest available ultra-wide frame with the main frame's id and timestamps.
Both streams use the bridge's dmabufs. Retire a buffer after BRIDGE_KEEP newer
ones, so VisionIPC readers have time to finish. Reconnect both cameras and
replace the VisionIPC server together on a failure of either stream.
Protocol: device/phh/treble/npilotos/camera/npilot_camera_stream.h.
"""
import collections
import contextlib
import os
import selectors
import socket
import struct
import time

import cereal.messaging as messaging
from msgq.visionipc import VisionIpcServer, VisionStreamType
from openpilot.common.realtime import set_core_affinity
from openpilot.common.swaglog import cloudlog
from openpilot.common.transformations.camera import NPILOT_ROAD_FOCAL_SCALE
from openpilot.system.npilot.camera40 import DUAL_SOCKET
from openpilot.system.npilot.camerad import CLOCK_LOG_NS, PAIR_DEADLINE_NS, PAIR_WAIT_S, PAIR_WINDOW_NS, STALL_GAP_NS, WIDE_MAX_AGE_NS, \
                                            Bridge, camera_state, write_focal_length

RETRY_S = 1.0


def connect_dual() -> tuple[Bridge, Bridge] | None:
  """Only this endpoint verifies mode 4/0 before sending both v4 headers."""
  with contextlib.ExitStack() as cleanup:
    main = cleanup.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    main.settimeout(15)
    try:
      main.connect(DUAL_SOCKET)
      # Only accept the ROM service. It creates the wide socket for this connection.
      _, uid, _ = struct.unpack('3i', main.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
      if uid != 0:
        raise ConnectionError('unexpected camera service UID')
      main.sendall(b'40')
      token, fds, flags, _ = socket.recv_fds(main, 1, 1)
      if token != b'W' or len(fds) != 1 or flags & socket.MSG_CTRUNC:
        for fd in fds:
          os.close(fd)
        raise ConnectionError('dual camera handshake failed')
      extra = cleanup.enter_context(socket.socket(fileno=fds[0]))
      extra.settimeout(15)
      road = Bridge(main)
      cleanup.callback(road.close)
      wide = Bridge(extra)
      cleanup.callback(wide.close)
      if road.layout != wide.layout or road.fps != wide.fps or road.fps != 20:
        raise ConnectionError('incompatible dual camera streams')
      main.settimeout(None)
      extra.settimeout(None)
      cleanup.pop_all()
      return road, wide
    except (OSError, struct.error, AssertionError) as e:
      cloudlog.warning(f'npilot camerad: mode 4/0 unavailable: {e}')
      return None


def create_server(road: Bridge, wide: Bridge) -> VisionIpcServer:
  vipc = VisionIpcServer('camerad')
  for stream, bridge in ((VisionStreamType.VISION_STREAM_ROAD, road), (VisionStreamType.VISION_STREAM_WIDE_ROAD, wide)):
    vipc.create_buffers_from_fds(stream, bridge.dup_fds(), 0, *bridge.layout)
  vipc.start_listener()
  return vipc


def main() -> None:
  set_core_affinity([6])  # like the comma camerad: core 6, no RT priority (controls run RT on 4-5)
  pm = messaging.PubMaster(['roadCameraState', 'wideRoadCameraState'])
  last_night = {'road': 0, 'wide': 0}  # the bridges' night, 0 day .. 1000, across reconnects
  while True:
    dual = connect_dual()
    if dual is None:
      time.sleep(RETRY_S)
      continue
    road, wide = dual
    cloudlog.warning('npilot camerad: IMX555 4 / S5K2LA 0')
    sel = selectors.DefaultSelector()
    held = None  # latest ultra-wide frame (buffer, timestamp_sof), returned when a newer one arrives
    # stall diagnosis: recent (event, frame id or buffer, ms since sof on CLOCK_BOOTTIME like the bridge)
    trace: collections.deque = collections.deque(maxlen=12)
    last_pub, last_clock_log = 0, 0
    try:
      write_focal_length(road.focal_length, NPILOT_ROAD_FOCAL_SCALE)  # sensor mode 4, on any phone
      vipc = create_server(road, wide)
      cloudlog.warning(f'npilot camerad: {road.width}x{road.height} @ {road.fps} Hz, stride {road.stride}, ' +
                       f'focal {road.focal_length:.1f} (used {road.focal_length * NPILOT_ROAD_FOCAL_SCALE:.1f}), ' +
                       f'{len(road.fds)} road and {len(wide.fds)} wide buffers')
      sel.register(road.sock, selectors.EVENT_READ, 'road')
      sel.register(wide.sock, selectors.EVENT_READ, 'wide')

      def night_of(stream: str, exposure_ns: int, night: int) -> int:
        # only a frame with its exposure has a night (an older bridge leaves the field unset: any value), and a
        # frame before the first result of a camera session keeps the last one (no jump on a reconnect)
        if exposure_ns > 0:
          last_night[stream] = min(max(night, 0), 1000)
        return last_night[stream]

      def publish(frame) -> None:
        nonlocal last_pub, last_clock_log
        buf, frame_id, sof, eof, exposure_ns, sensitivity, night = frame
        night = night_of('road', exposure_ns, night)
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        if now - last_clock_log > CLOCK_LOG_NS:
          # frame timestamps are BOOTTIME, logMonoTime is MONOTONIC: this offset lines them up for latency analysis
          cloudlog.warning(f'npilot camerad: boottime - monotonic {now - time.clock_gettime_ns(time.CLOCK_MONOTONIC)} ns')
          last_clock_log = now
        trace.append(('pub', frame_id, round((now - sof) / 1e6, 1)))
        if last_pub and now - last_pub > STALL_GAP_NS:
          cloudlog.warning(f'npilot camerad: road publish gap {(now - last_pub) / 1e6:.0f} ms, trace {list(trace)}')
        last_pub = now
        if held is None or abs(sof - held[1]) >= WIDE_MAX_AGE_NS:
          raise ConnectionError('mode 4/0 lost wide frame')
        vipc.send_buffer(VisionStreamType.VISION_STREAM_ROAD, buf, frame_id, sof, eof)
        wide_buf, _, exp, iso, level = held
        pm.send('wideRoadCameraState', camera_state('wideRoadCameraState', frame_id, sof, eof, exp, iso, night_of('wide', exp, level)))
        vipc.send_buffer(VisionStreamType.VISION_STREAM_WIDE_ROAD, wide_buf, frame_id, sof, eof)
        road.retire(buf)
        pm.send('roadCameraState', camera_state('roadCameraState', frame_id, sof, eof, exposure_ns, sensitivity, night))

      def paired(sof: int) -> bool:
        # the held ultra-wide frame is the nearest one: the next is a frame period after it
        return held is not None and abs(sof - held[1]) <= PAIR_WINDOW_NS

      pending, pending_deadline = None, 0.  # main frame waiting for its ultra-wide frame
      while True:
        timeout = max(0., pending_deadline - time.monotonic()) if pending else RETRY_S
        events = sel.select(timeout=timeout)
        # An overdue road frame still needs the wide frame already in the
        # socket. Process it before another road frame forces publication.
        if pending and len(events) > 1:
          events.sort(key=lambda event: event[0].data != 'wide')
        if pending and not events:
          trace.append(('wait_timeout', pending[1], round((time.monotonic() - pending_deadline) * 1e3, 1)))
          publish(pending)
          pending = None
        for key, _ in events:
          if key.data == 'wide':
            buf, _, sof, _, w_exposure_ns, w_sensitivity, w_night = wide.recv_frame()
            trace.append(('wide_recv', buf, round((time.clock_gettime_ns(time.CLOCK_BOOTTIME) - sof) / 1e6, 1)))
            if held is not None:
              wide.retire(held[0])
            held = (buf, sof, w_exposure_ns, w_sensitivity, w_night)
            if pending and (paired(pending[2]) or time.monotonic() >= pending_deadline):
              publish(pending)
              pending = None
            continue

          buf, frame_id, sof, eof, exposure_ns, sensitivity, night = road.recv_frame()
          trace.append(('road_recv', frame_id, round((time.clock_gettime_ns(time.CLOCK_BOOTTIME) - sof) / 1e6, 1)))
          if pending:
            publish(pending)
          pending = (buf, frame_id, sof, eof, exposure_ns, sensitivity, night)
          if paired(sof):
            publish(pending)
            pending = None
          else:
            wait = min(PAIR_WAIT_S, (sof + PAIR_DEADLINE_NS - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 1e9)
            # Finish the event batch and poll without blocking if already late.
            pending_deadline = time.monotonic() + max(0., wait)
    except (ConnectionError, OSError, AssertionError) as e:
      cloudlog.exception(f'npilot camerad: {e}')
    finally:
      sel.close()
      road.close()
      wide.close()
      vipc = None  # destroy the listener and its fds before connecting again
    time.sleep(RETRY_S)
