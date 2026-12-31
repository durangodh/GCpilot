"""Whether nobody is, or is about to be, close ahead on the side the auto turn control turns to."""
import math

FRONT_GAP_MIN_M = 5.0
FRONT_PREDICT_SEC = 3.0


def front_clear(radar, *, left=False):
  try:
    errors = radar.radarErrors
    if any((errors.canError, errors.radarFault, errors.wrongConfig, errors.radarUnavailableTemporary)):
      return False
    leads = (*radar.leadsLeft, radar.leadLeft) if left else (*radar.leadsRight, radar.leadRight)
    for lead in leads:
      if not lead.status:
        continue
      distance = lead.dRel
      if not math.isfinite(distance):
        return False
      if distance < 0:
        continue  # behind: the blind spot warning
      relative_speed = lead.vRel
      if not math.isfinite(relative_speed):
        return False
      if distance < FRONT_GAP_MIN_M or distance + relative_speed * FRONT_PREDICT_SEC < FRONT_GAP_MIN_M:
        return False
    return True
  except (AttributeError, TypeError, ValueError):
    return False
