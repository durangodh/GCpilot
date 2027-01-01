"""Traffic lights seen by the road camera: the Jetson finds them (s20/jetson/light), this folder sends it the picture and tells the others.

observer.py (signal_lightd) cuts out of the road camera what the recognition's own camera would show, sends it over the cable and publishes
what came back (s20SignalLight). selfdrive/controls/lib/signal_light.py holds the start at a red by it and slows down for one.
SignalCamera: 0 off, 1 shown and recorded only, 2 holds the start too, 3 slows down for a red too."""
OFF, SHOW, HOLD, SLOW = range(4)
NO_LINK, RESTING, WATCHING = range(3)  # s20SignalLight.state
UNKNOWN, RED, GREEN = range(3)  # of a light
COLORS = {'red': RED, 'green': GREEN}


def read_mode(params):
  mode = params.get("SignalCamera", return_default=True)
  return mode if mode in (SHOW, HOLD, SLOW) else OFF
