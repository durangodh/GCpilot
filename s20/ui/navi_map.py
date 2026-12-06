"""
The nav app's map picture on the right of the driving screen, as g_blinker's MAP mode (UI panel: ShowMapboxMap,
ShowRouteMapAlways):

- shown above the bottom-right navi panel while a route is on and either ShowRouteMapAlways is on, or NOO is on and a
  turn / fork / U-turn / rotary is near: 160-200 m ahead on roads up to 50 km/h, 200-350 m up to 100 km/h, 1000 m for a
  U-turn (the road's speed limit, 50 when unknown)
- it comes after 0.2 s of that and goes 5 s after it ends; the picture must be newer than 2.5 s
- s20navid writes the picture to /dev/shm (the S20 HUD's map); the screen app cannot read the chroot's /dev/shm, so
  while the map is shown the newest one is copied to the shared folder (/s20share/navi_map.jpg, at most 3 times a
  second) and ui.json says when ("navi"."map"."t", ms)
"""
import os
import shutil
import time

from s20.navi.navid import MAP_FILE as SRC  # the S20 HUD's map picture, in /dev/shm
DST = os.path.join(os.getenv("S20_SHARE", "/s20share"), "navi_map.jpg")

ENTER_S, EXIT_S = 0.2, 5.0
FRESH_S = 2.5          # the picture's age limit
GUIDE_FRESH_S = 3.0    # the turn guidance's age limit
ROUTE_FRESH_S = 35.0   # the nav app's state at all
COPY_S = 0.33          # copies to the shared folder at most this often

LEFT_TURN, RIGHT_TURN = (12, 16), (13, 19)
LEFT_FORK = (7, 17, 44, 75, 76, 102, 105, 112, 115, 118)
RIGHT_FORK = (6, 43, 73, 74, 101, 104, 111, 114, 117, 123, 124)


def navigation_kind(turn_type: int, text: str) -> str:
  """g_blinker navigationKind: "turn", "fork", "uturn", "rotary" or "" for the nav app's turn type / instruction"""
  if turn_type in LEFT_TURN or turn_type in RIGHT_TURN:
    return "turn"
  if turn_type in LEFT_FORK or turn_type in RIGHT_FORK:
    return "fork"
  if turn_type == 14:
    return "uturn"
  if 131 <= turn_type <= 142:
    return "rotary"
  t = (text or "").lower()
  if "유턴" in t or "u-turn" in t or "uturn" in t:
    return "uturn"
  fork = "분기" in t or "진출" in t or "fork" in t
  if any(k in t for k in ("좌회전", "왼쪽", "left", "우회전", "오른쪽", "right")):
    return "fork" if fork else "turn"
  return ""


def start_distance(limit_kph: float, kind: str) -> float:
  """how far ahead of the turn the map comes (g_blinker, from c3-wip AutoTurnMapChange)"""
  if kind == "uturn":
    return 1000.0
  v = min(max(limit_kph if limit_kph > 0 else 50.0, 30.0), 100.0)
  return 160.0 + (v - 30.0) * 2.0 if v <= 50.0 else 200.0 + (v - 50.0) * 3.0


def _num(d, k, default=-1.0):
  try:
    return float(d.get(k))
  except (TypeError, ValueError, AttributeError):
    return default


def map_request(root, road_limit_kph: float, settings: dict, now: float) -> tuple[bool, bool]:
  """-> (route on, map wanted) from the guide file (s20navi_guide.json) and the settings"""
  if not isinstance(root, dict):
    return False, False
  times = root.get("stream_updated_at_ms") or {}
  g = root.get("guidance_current") if isinstance(root.get("guidance_current"), dict) else {}
  r = root.get("route") if isinstance(root.get("route"), dict) else {}
  g_age = now - _num(times, "guidance_current", 0.0) / 1000.0
  r_age = now - _num(times, "route", 0.0) / 1000.0
  if min(g_age, r_age) > ROUTE_FRESH_S:
    return False, False
  guide_fresh = -5.0 <= g_age <= GUIDE_FRESH_S
  dist, turn = _num(g, "distance_m"), int(_num(g, "turn_type"))
  text = str(g.get("main_text") or "")
  present = dist > 0 or turn > 0 or bool(text.strip())
  route_on = _num(r, "remain_distance_m", 0.0) > 0 or (guide_fresh and present)
  if not route_on or not settings.get("ShowMapboxMap", 1):
    return route_on, False
  if settings.get("ShowRouteMapAlways", 0):
    return True, True
  kind = navigation_kind(turn, text)
  near = (bool(settings.get("NavigationOnOpenpilot", 0)) and guide_fresh and dist >= 0 and kind != "" and
          dist <= start_distance(road_limit_kph, kind))
  return True, near


class NaviMap:
  def __init__(self, src: str = SRC, dst: str = DST):
    self.src, self.dst = src, dst
    self.mode = False
    self.enter_since = self.exit_since = None
    self.copied_mtime, self.copied_at, self.shown_t = None, -1e9, None

  def update(self, root, road_limit_kph: float, settings: dict, now: float | None = None,
             mono: float | None = None) -> dict | None:
    """-> {"t": ms of the picture in the shared folder} while the map is shown, else None"""
    now = time.time() if now is None else now
    mono = time.monotonic() if mono is None else mono
    route_on, want = map_request(root, road_limit_kph, settings, now)
    if not route_on or not settings.get("ShowMapboxMap", 1):
      self.mode, self.enter_since, self.exit_since = False, None, None
    elif want:
      self.exit_since = None
      self.enter_since = mono if self.enter_since is None else self.enter_since
      if mono - self.enter_since >= ENTER_S:
        self.mode = True
    else:
      self.enter_since = None
      if self.mode:
        self.exit_since = mono if self.exit_since is None else self.exit_since
        if mono - self.exit_since >= EXIT_S:
          self.mode, self.exit_since = False, None
    if not self.mode:
      self.copied_mtime, self.shown_t = None, None  # the newest picture right away when it comes back
      return None
    try:
      mtime = os.path.getmtime(self.src)
    except OSError:
      return None
    if now - mtime > FRESH_S:
      return None
    if mtime != self.copied_mtime and mono - self.copied_at >= COPY_S:
      try:
        shutil.copyfile(self.src, self.dst + ".tmp")
        os.chmod(self.dst + ".tmp", 0o644)
        os.replace(self.dst + ".tmp", self.dst)
        self.copied_mtime, self.copied_at, self.shown_t = mtime, mono, int(mtime * 1000)
      except OSError:
        pass
    return {"t": self.shown_t} if self.shown_t is not None else None
