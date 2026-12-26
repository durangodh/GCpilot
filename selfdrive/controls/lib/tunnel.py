"""In a tunnel: the camera's exposure says dark and the GPS fixes have stopped.

Either alone is not enough: at night the camera is dark everywhere, and a daytime car park or a bad sky view loses the
GPS. Two tunnels of a daytime drive (2026-12-26): dark (measuredGreyFraction over 0.6) at the portal, the last fix
within 2 s of it; at the exit bright within 4 s, fixes again within 6 s.
"""
DARK_ON, DARK_OFF = 0.6, 0.35   # roadCameraState.measuredGreyFraction, 0 day .. 1 night
GPS_LOST_S = 2.5                # the fixes come every second
GPS_BACK_S = 1.5
V_ON = 30 / 3.6                 # m/s, not a car park
ENTER_S, EXIT_S = 0.5, 1.0      # how long before it changes


class Tunnel:
  def __init__(self, dt):
    self.dt = dt
    self.inside = False
    self.had_gps = False  # without any fix since the start a missing one says nothing
    self.t = 0.0

  def update(self, dark: float, gps_age: float | None, v_ego: float) -> bool:
    """gps_age: seconds since the last fix, None before the first one"""
    self.had_gps |= gps_age is not None and gps_age < GPS_BACK_S
    if self.inside:
      change = dark < DARK_OFF or gps_age is None or gps_age < GPS_BACK_S
      hold = EXIT_S
    else:
      change = self.had_gps and dark > DARK_ON and gps_age is not None and gps_age > GPS_LOST_S and v_ego > V_ON
      hold = ENTER_S
    self.t = self.t + self.dt if change else 0.0
    if self.t >= hold - 1e-6:
      self.inside = not self.inside
      self.t = 0.0
    return self.inside
