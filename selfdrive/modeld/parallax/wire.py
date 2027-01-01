"""What goes between the phone (jetson.py) and the Jetson (s20/jetson/parallax_server.py): a request of each frame, one short answer.
Both ends say HELLO first; another VERSION there means that the other end is to be updated."""
import struct

import numpy as np

from openpilot.selfdrive.modeld.parallax import WIDTH
from openpilot.selfdrive.modeld.parallax.network import Forecast, Frame

PORT = 5601
VERSION = 2  # another one whenever the messages or the network change
HELLO = struct.pack('<4sI', b'NPLX', VERSION)
REQUEST = struct.Struct('<B7xqqdd4?4x')  # what follows, frame, time, speed, curvature, blinkers, blind spots
ANSWER = struct.Struct('<q??6xddd')      # frame, there is a forecast, stop, accel, curvature, s
ROW, SAME_ROW, STRIPS, AUDIO = 1, 2, 4, 8
STRIPS_SHAPE, WIDE_SHAPE, MEL_SHAPE = (2, 80, 80), (80, 304), (16, 128)


def read(sock, n):
  data = bytearray(n)
  view = memoryview(data)
  while view:
    got = sock.recv_into(view)
    if not got:
      raise ConnectionError('closed')
    view = view[got:]
  return data


def pack_request(frame, audio, last_row):
  """last_row: the row of the frame sent before"""
  what, parts = 0, []
  if frame.row is not None and frame.row is last_row:
    what |= SAME_ROW
  elif frame.row is not None:
    what |= ROW
    parts.append(np.ascontiguousarray(frame.row, np.float32))
  if frame.strips is not None and frame.wide is not None:
    what |= STRIPS
    parts += [np.ascontiguousarray(frame.strips, np.uint8), np.ascontiguousarray(frame.wide, np.uint8)]
  if audio is not None:
    what |= AUDIO
    parts += [np.ascontiguousarray(audio[0], np.float32), np.ascontiguousarray(audio[1], np.uint8)]
  head = REQUEST.pack(what, frame.frame_id, frame.timestamp_ns, frame.v_ego, frame.curvature, bool(frame.left_blinker), bool(frame.right_blinker),
                      bool(frame.left_blindspot), bool(frame.right_blindspot))
  return b''.join([head, *(p.tobytes() for p in parts)])


def read_request(sock, last_row):
  """-> Frame, audio"""
  what, frame_id, timestamp_ns, v_ego, curvature, *lamps = REQUEST.unpack(read(sock, REQUEST.size))
  row = last_row if what & SAME_ROW else None
  strips = wide = audio = None
  if what & ROW:
    row = np.frombuffer(read(sock, 4 * WIDTH), np.float32)
  if what & STRIPS:
    strips = np.frombuffer(read(sock, int(np.prod(STRIPS_SHAPE))), np.uint8).reshape(STRIPS_SHAPE)
    wide = np.frombuffer(read(sock, int(np.prod(WIDE_SHAPE))), np.uint8).reshape(WIDE_SHAPE)
  if what & AUDIO:
    mel = np.frombuffer(read(sock, 4 * int(np.prod(MEL_SHAPE))), np.float32).reshape(MEL_SHAPE)
    audio = mel, np.frombuffer(read(sock, MEL_SHAPE[0]), np.uint8).astype(bool)
  return Frame(row, frame_id, timestamp_ns, v_ego, curvature, *lamps, strips, wide), audio


def pack_answer(frame_id, forecast, seconds):
  if forecast is None:
    return ANSWER.pack(frame_id, False, False, 0., 0., seconds)
  return ANSWER.pack(frame_id, True, forecast.should_stop, forecast.accel, forecast.curvature, seconds)


def unpack_answer(data):
  """-> its frame, Forecast or None"""
  frame_id, there, stop, accel, curvature, _ = ANSWER.unpack(data)
  return frame_id, Forecast(accel, curvature, stop) if there else None
