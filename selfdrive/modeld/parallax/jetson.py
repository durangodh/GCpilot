"""The phone's end of Parallax on the Jetson: its own connection beside the big model's, which it can neither delay nor break."""
import socket
import threading
import time

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.parallax import WIDTH
from openpilot.selfdrive.modeld.parallax.wire import ANSWER, HELLO, PORT, pack_request, read, unpack_answer

ANSWER_S = 0.03
LATE_LIMIT = 5  # answers in a row, then the phone takes over
LATE = object()  # this frame's answer did not come in time; the last forecast still counts for a moment
CONNECT_S = 2.0
RETRY_S = 5.0
RETRY_OLD_S = 60.0  # it has another version


class JetsonParallax:
  def __init__(self, port=PORT):
    self.port = port
    self.host: str | None = None  # the big model's server
    self.sock: socket.socket | None = None
    self.peer = None
    self.retry_at = 0.0
    self.connecting = False
    self.last_row = None
    self.late = 0
    self.got = b''  # of the next answer
    self.told = False  # that the big model does not drive

  def ask(self, frame, audio):
    """-> Forecast; LATE; None: no connection, or nothing yet"""
    has_row = frame.row is not None and frame.row.size == WIDTH
    if not has_row:
      if self.sock is None or self.told:
        return None
    elif self.sock is None or self.peer != self.host:
      self.connect_soon()
      return None
    try:
      self.sock.sendall(pack_request(frame, audio, self.last_row) if has_row else pack_request(type(frame)(None, frame.frame_id, 0, 0., 0.), None, None))
      self.last_row, self.told = frame.row if has_row else None, not has_row
      return self.answer(frame.frame_id)
    except OSError as e:
      cloudlog.warning(f"parallax on the Jetson: {e!r}")
      self.close()
      return None

  def answer(self, frame_id):
    until = time.monotonic() + ANSWER_S
    while True:
      try:
        self.sock.settimeout(max(1e-3, until - time.monotonic()))
        while len(self.got) < ANSWER.size:
          part = self.sock.recv(ANSWER.size - len(self.got))
          if not part:
            raise ConnectionError('closed')
          self.got += part
      except TimeoutError:
        self.late += 1
        if self.late >= LATE_LIMIT:
          raise
        return LATE
      finally:
        self.sock.settimeout(ANSWER_S)
      answered, forecast = unpack_answer(self.got)
      self.got = b''
      if answered == frame_id:
        self.late = 0
        return forecast

  def close(self):
    sock, self.sock = self.sock, None
    if sock is not None:
      sock.close()
    self.last_row, self.told, self.late, self.got = None, False, 0, b''
    self.retry_at = time.monotonic() + RETRY_S

  def connect_soon(self):
    if self.sock is not None:
      self.close()
      self.retry_at = 0.0
    if self.host is None or self.connecting or time.monotonic() < self.retry_at:
      return
    self.connecting = True
    threading.Thread(target=self.connect, args=(self.host,), daemon=True).start()

  def connect(self, host):
    wait = RETRY_S
    try:
      sock = socket.create_connection((host, self.port), CONNECT_S)
      try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(HELLO)
        if read(sock, len(HELLO)) != HELLO:
          wait = RETRY_OLD_S
          raise ConnectionError("another version there: run its installer again")
        sock.settimeout(ANSWER_S)
      except BaseException:
        sock.close()
        raise
      self.peer, self.sock = host, sock
      cloudlog.event("parallaxOnJetson", host=host)
    except OSError as e:
      cloudlog.warning(f"parallax on the Jetson: {e!r}")
      self.retry_at = time.monotonic() + wait
    finally:
      self.connecting = False
