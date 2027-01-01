"""What goes between the phone (selfdrive/modeld/signal_light/observer.py) and the Jetson (server.py, beside this file): a picture, then what
was seen in it. Both ends say HELLO first; another VERSION there means that the other end is to be updated."""
import json
import struct

PORT = 5603
VERSION = 1  # another one whenever the messages change
HELLO = struct.pack('<4sI', b'NPSL', VERSION)
WIDTH, HEIGHT, FOCAL = 1344, 760, 1141.5  # the camera the recognition was made with (comma 4); every box is in its pixels
ROWS = 520  # from the top; no light is looked for below, the rest stays here
PICTURE = WIDTH * ROWS * 3 // 2  # NV12
REQUEST = struct.Struct('<B7xqd')  # what, frame, seconds
NEW, STOPPED = 1, 2  # nothing of the pictures before counts; the car stands in D
ANSWER = struct.Struct('<qdI4x')  # frame, CPU seconds, length of the JSON that follows
ANSWER_MAX = 1 << 16


def read(sock, n):
  data = bytearray(n)
  view = memoryview(data)
  while view:
    got = sock.recv_into(view)
    if not got:
      raise ConnectionError('closed')
    view = view[got:]
  return data


def pack_answer(frame_id, seconds, result):
  text = json.dumps(result, allow_nan=False, separators=(',', ':')).encode()
  return ANSWER.pack(frame_id, seconds, len(text)) + text


def read_answer(sock):
  """-> its frame, CPU seconds, {'state', 'tracks'}"""
  frame_id, seconds, length = ANSWER.unpack(read(sock, ANSWER.size))
  if length > ANSWER_MAX:
    raise ValueError('answer too long')
  return frame_id, seconds, json.loads(read(sock, length))
