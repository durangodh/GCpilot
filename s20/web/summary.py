"""GC web: a drive summary for an AI agent (or a person) to read, GET /api/summary.json.

One drive (?route=<route>) or every drive of a day (?day=YYYY-MM-DD, default today, by the phone's clock), from the
qlog of each segment (?log=rlog for the full log, slower). The numbers are what the log says, nothing is judged:
  drive       time, distance, engaged time, top speed, disengagements (when, speed, the alert then), alerts by name
  long        while openpilot drives the accel: the requested accel vs the car's accel by speed band, the hardest
              braking, sharp changes of the request, the stops (lead distance at the stop, signal stops), the starts
              behind a lead (delay), the following time gap and close calls, gas overrides, the plan's source
  lat         while openpilot steers, over 18 km/h and the driver not steering: the lateral accel error (desired vs
              actual) by speed band and in left / right curves, steering saturation, the driver's steering overrides, the learned torque and
              vehicle parameters at the end
  settings    every setting of the phone's settings panels (key, name, value, default), the long tuning params and the
              nTune files, so a recommendation can name the setting to change
Units: km/h, m, s, m/s^2. t is the time in the drive (s from its first segment's start)."""
import json
import math
import os
import re
import time
from collections import OrderedDict, deque

import numpy as np

SAMPLE_DT = 0.1          # s, every log is read at 10 Hz (a qlog's carState rate), so a qlog and an rlog agree
GAP_DT = 1.0             # s, a longer pause between samples (a dropped piece of the log) is not counted
LONG_LAG = 0.3           # s, the car's accel is compared with the request this long before
LAT_MIN_V = 5.0          # m/s, no lateral numbers below 18 km/h
SPEED_BANDS = (0, 20, 40, 60, 80, 100, 300)  # km/h
HARD_BRAKE = -2.5        # m/s^2, the car's accel below this is a hard brake
HARD_BRAKE_GAP = 2.0     # s, a hard brake within this of the last is the same one
REQUEST_JERK = 2.5       # m/s^3, a change of the request faster than this is counted
STOP_V = 0.2             # m/s, stopped
MOVING_V = 3.0           # m/s, a stop is counted after moving faster than this
START_LEAD_V = 1.0       # m/s, the lead has started
START_EGO_V = 0.5        # m/s, ego has started
CLOSE_TTC = 2.5          # s, closing on the lead with less time to collision than this is a close call
CURVE_LAT_ACCEL = 0.5    # m/s^2, a curve (left > 0, right < 0) for the curve error
MAX_EVENTS = 40          # at most this many listed events of each kind (the counts are complete)
CACHE_SEGMENTS = 240
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
LONG_PARAMS = ("ExperimentalMode", "LongitudinalPersonality", "LeadAccelResponse", "LeadAccelResponseTF1",
               "LeadAccelResponseTF2", "LeadAccelResponseTF3", "LeadAccelResponseTF4",
               "TFollowGap1", "TFollowGap2", "TFollowGap3", "TFollowGap4", "SpeedTFFactor", "TFollowDecelBoost",
               "CruiseEcoControl", "DynamicTFollowLC", "AChangeCostStarting",
               "TrafficStopDistanceAdjust", "CurveSpeedMode", "CurveExtraBrake", "LeadStartLevel") \
  + tuple(f"CruiseMaxVals{i}" for i in range(7))
NTUNE_DIR = "/data/ntune"

ABOUT = {
  "ko": ("GC pilot 주행 요약. 로그에 있는 값 그대로이고 판단은 없습니다. 단위: km/h, m, s, m/s². t 는 주행 시작부터 초. "
        + "long 은 openpilot 이 가감속할 때(정지 중 제외), lat 은 조향할 때(18 km/h 이상, 운전자가 핸들을 잡고 돌리는 중 제외)만 셉니다. "
        + "accel_error = 차의 실제 가속 - 0.3초 전 요청 가속 (+ 이면 요청보다 더 가속/덜 감속). "
        + "lat_accel_error = (목표 곡률 - 실제 곡률) x 속도² (+ 이면 왼쪽으로 덜 돎). "
        + "settings 의 key 가 바꿀 설정 이름입니다 (GC 웹 설정 탭, nTune 은 폰의 nTune 화면)."),
  "en": ("GC pilot drive summary, the log's numbers as they are. Units: km/h, m, s, m/s^2; t: s from the drive's start. "
        + "long counts only while openpilot controls the accel (not at a standstill), lat only while it steers above 18 km/h "
        + "and the driver is not steering. "
        + "accel_error = the car's accel - the accel requested 0.3 s before (+: more accel / less braking than asked). "
        + "lat_accel_error = (desired - actual curvature) x speed^2 (+: turning less to the left than desired). "
        + "settings: key is the setting to change (GC web settings tab; nTune on the phone's nTune screen)."),
}


def _r(x, n=2):
  return None if x is None or not math.isfinite(x) else round(float(x), n)


def _pct(values, q):
  return _r(float(np.percentile(values, q))) if len(values) else None


def _band(kph: float) -> int:
  for i in range(len(SPEED_BANDS) - 1):
    if kph < SPEED_BANDS[i + 1]:
      return i
  return len(SPEED_BANDS) - 2


def band_names() -> list[str]:
  return [f"{SPEED_BANDS[i]}-{SPEED_BANDS[i + 1]}" if i < len(SPEED_BANDS) - 2 else f"{SPEED_BANDS[i]}+"
          for i in range(len(SPEED_BANDS) - 1)]


class SegmentReader:
  """one segment's log, read at 10 Hz: per sample rows and the events"""

  def __init__(self, t0: float):
    self.t0 = t0  # the segment's start in the drive (s)
    self.rows: list[tuple] = []
    self.events: dict[str, list] = {"disengage": [], "hard_brake": [], "stop": [], "start": [], "close_call": []}
    self.alerts: dict[str, int] = {}
    self.counts = {"gas_override": 0, "steer_override": 0, "saturated": 0, "lane_change_blinker": 0,
                   "request_jerk_samples": 0}
    self.plan_source: dict[str, float] = {}
    self.last: dict = {}
    self.car = None
    self.lat_controller = None

  # the latest of each service; a carState after SAMPLE_DT makes a sample
  def read(self, data: bytes) -> None:
    from cereal import log
    start = None
    last_sample = None
    prev_names: set = set()
    lat: dict = {}
    cc = cs_ctl = rs = plan = sd = None
    prev = {}
    accel_hist: deque = deque()
    hard_until = -1e9
    moving = False
    stopped_since = None
    lead_start = None
    close_until = -1e9
    for ev in log.Event.read_multiple_bytes(data):
      kind = ev.which()
      if start is None and kind != "initData":
        start = ev.logMonoTime
      if kind == "carControl":
        cc = ev.carControl
      elif kind == "controlsState":
        cs_ctl = ev.controlsState
      elif kind == "radarState":
        rs = ev.radarState
      elif kind == "longitudinalPlan":
        plan = ev.longitudinalPlan
      elif kind == "selfdriveState":
        sd = ev.selfdriveState
      elif kind == "onroadEvents":
        names = {str(e.name) for e in ev.onroadEvents}
        for n in names - prev_names:
          self.alerts[n] = self.alerts.get(n, 0) + 1
        prev_names = names
      elif kind == "carParams":
        cp = ev.carParams
        self.car = {"fingerprint": str(cp.carFingerprint), "openpilot_long": bool(cp.openpilotLongitudinalControl)}
        try:
          self.lat_controller = cp.lateralTuning.which()
        except Exception:
          pass
      elif kind == "liveTorqueParameters":
        p = ev.liveTorqueParameters
        lat["torque"] = {"latAccelFactor": _r(p.latAccelFactorFiltered, 3), "latAccelOffset": _r(p.latAccelOffsetFiltered, 3),
                         "friction": _r(p.frictionCoefficientFiltered, 3), "liveValid": bool(p.liveValid),
                         "useParams": bool(p.useParams), "totalBucketPoints": _r(p.totalBucketPoints, 0)}
      elif kind == "liveParameters":
        p = ev.liveParameters
        lat["vehicle"] = {"steerRatio": _r(p.steerRatio, 3), "stiffnessFactor": _r(p.stiffnessFactor, 3),
                          "angleOffsetDeg": _r(p.angleOffsetDeg, 2), "angleOffsetAverageDeg": _r(p.angleOffsetAverageDeg, 2),
                          "valid": bool(p.valid)}
      elif kind == "carState":
        t = (ev.logMonoTime - start) / 1e9 if start is not None else 0.0
        if last_sample is not None and t - last_sample < SAMPLE_DT - 0.005:
          continue
        dt = 0.0 if last_sample is None or t - last_sample > GAP_DT else t - last_sample
        last_sample = t
        s = ev.carState
        td = self.t0 + t
        v = float(s.vEgo)
        a = float(s.aEgo)
        enabled = bool(sd.enabled) if sd is not None else False
        long_on = bool(cc.longActive) if cc is not None else False
        lat_on = bool(cc.latActive) if cc is not None else False
        req = float(cc.actuators.accel) if cc is not None else 0.0
        lead = rs.leadOne if rs is not None else None
        has_lead = bool(lead.status) if lead is not None else False
        d_rel = float(lead.dRel) if has_lead else math.nan
        v_lead = float(lead.vLead) if has_lead else math.nan
        alert = (str(sd.alertText1) + " " + str(sd.alertText2)).strip() if sd is not None else ""

        # disengagement
        if prev.get("enabled") and not enabled and len(self.events["disengage"]) < MAX_EVENTS:
          cause = "brake" if s.brakePressed else ("cruise_off" if not s.cruiseState.enabled else "other")
          self.events["disengage"].append({"t": _r(td, 1), "kph": _r(v * 3.6, 0), "cause": cause, "alert": alert})
        elif prev.get("enabled") and not enabled:
          self.events.setdefault("disengage_more", []).append(1)

        accel_hist.append((t, req))
        while len(accel_hist) > 1 and accel_hist[1][0] <= t - LONG_LAG:
          accel_hist.popleft()
        req_lag = accel_hist[0][1]

        if long_on and v > STOP_V:  # not at a standstill: the stop hold's request is no accel to follow
          err = a - req_lag
          jerk = (req - prev["req"]) / dt if dt > 0 and "req" in prev and prev.get("long_on") else 0.0
          if abs(jerk) > REQUEST_JERK:
            self.counts["request_jerk_samples"] += 1
          if s.gasPressed and not prev.get("gas"):
            self.counts["gas_override"] += 1
          if plan is not None:
            src = str(plan.longitudinalPlanSource)
            self.plan_source[src] = self.plan_source.get(src, 0.0) + dt
          # hard braking
          if a < HARD_BRAKE:
            if t > hard_until and len(self.events["hard_brake"]) < MAX_EVENTS:
              self.events["hard_brake"].append({"t": _r(td, 1), "kph": _r(v * 3.6, 0), "min_accel": _r(a),
                                                "request": _r(req), "lead_m": _r(d_rel, 1),
                                                "lead_kph": _r(v_lead * 3.6, 0)})
            elif self.events["hard_brake"] and t <= hard_until:
              e = self.events["hard_brake"][-1]
              e["min_accel"] = min(e["min_accel"], _r(a))
            hard_until = t + HARD_BRAKE_GAP
          # close call
          closing = v - v_lead if has_lead else 0.0
          if has_lead and closing > 0.5 and d_rel / closing < CLOSE_TTC and v > 2.0:
            if t > close_until and len(self.events["close_call"]) < MAX_EVENTS:
              self.events["close_call"].append({"t": _r(td, 1), "kph": _r(v * 3.6, 0), "lead_m": _r(d_rel, 1),
                                                "lead_kph": _r(v_lead * 3.6, 0), "ttc_s": _r(d_rel / closing, 1),
                                                "accel": _r(a), "request": _r(req)})
            close_until = t + 3.0
        else:
          err = math.nan

        # stops and starts (openpilot driving)
        if v > MOVING_V:
          moving = True
        if long_on and moving and v < STOP_V:
          moving = False
          stopped_since = t
          lead_start = None
          if len(self.events["stop"]) < MAX_EVENTS:
            sig = int(plan.signalStopGo) if plan is not None else 0
            self.events["stop"].append({"t": _r(td, 1), "lead_m": _r(d_rel, 1), "signal": sig == 1})
          else:
            self.events.setdefault("stop_more", []).append(1)
        if stopped_since is not None:
          if has_lead and v_lead > START_LEAD_V and lead_start is None:
            lead_start = t
          if v > START_EGO_V:
            if long_on and lead_start is not None and len(self.events["start"]) < MAX_EVENTS:
              self.events["start"].append({"t": _r(td, 1), "delay_s": _r(t - lead_start, 1),
                                           "stopped_s": _r(t - stopped_since, 1)})
            stopped_since = None
          elif not long_on:
            stopped_since = None

        # lateral
        lat_err = math.nan
        des_lat = math.nan
        sat = False
        if lat_on and cs_ctl is not None and v > LAT_MIN_V:
          if not s.steeringPressed:  # the driver's own steering is no error of openpilot's
            des_lat = float(cs_ctl.desiredCurvature) * v * v
            lat_err = (float(cs_ctl.desiredCurvature) - float(cs_ctl.curvature)) * v * v
          try:
            which = cs_ctl.lateralControlState.which()
            sat = bool(getattr(cs_ctl.lateralControlState, which).saturated)
          except Exception:
            sat = False
          if sat and not prev.get("sat"):
            self.counts["saturated"] += 1
          if s.steeringPressed and not prev.get("steer"):
            self.counts["steer_override"] += 1
        if lat_on and (s.leftBlinker or s.rightBlinker) and not prev.get("blinker"):
          self.counts["lane_change_blinker"] += 1

        gap = d_rel / v if has_lead and long_on and v > 5.0 else math.nan
        self.rows.append((dt, v, a, float(enabled), float(long_on), float(lat_on), req, err, gap, lat_err, des_lat,
                          float(sat and lat_on), float(bool(s.steeringPressed) and lat_on and v > LAT_MIN_V)))
        prev = {"enabled": enabled, "req": req, "long_on": long_on, "gas": bool(s.gasPressed), "sat": sat,
                "steer": bool(s.steeringPressed), "blinker": bool(s.leftBlinker or s.rightBlinker)}
    self.last = lat

  def result(self) -> dict:
    arr = np.array(self.rows, dtype=np.float32).reshape(-1, 13)
    return {"rows": arr, "events": self.events, "alerts": self.alerts, "counts": self.counts,
            "plan_source": self.plan_source, "last": self.last, "car": self.car, "lat_controller": self.lat_controller}


_cache: "OrderedDict[tuple, dict]" = OrderedDict()


def read_segment(path: str, t0: float, reader_fn) -> dict:
  """a segment's result, kept while the file is unchanged"""
  st = os.stat(path)
  key = (path, st.st_size, st.st_mtime)
  hit = _cache.get(key)
  if hit is not None:
    _cache.move_to_end(key)
    return hit
  seg = SegmentReader(t0)
  with open(path, "rb") as f:
    seg.read(reader_fn(f))
  out = seg.result()
  _cache[key] = out
  while len(_cache) > CACHE_SEGMENTS:
    _cache.popitem(last=False)
  return out


def combine(parts: list[dict]) -> dict:
  """the drive's numbers from its segments' results"""
  rows = np.concatenate([p["rows"] for p in parts]) if parts else np.zeros((0, 13), np.float32)
  dt, v, a, en, lon, lat_on, req, err, gap, lat_err, des_lat, sat, steer = (rows[:, i] for i in range(13))
  kph = v * 3.6
  events: dict[str, list] = {}
  more: dict[str, int] = {}
  alerts: dict[str, int] = {}
  counts: dict[str, int] = {}
  plan_source: dict[str, float] = {}
  last: dict = {}
  car = None
  lat_controller = None
  for i, p in enumerate(parts):
    for k, lst in p["events"].items():
      if k.endswith("_more"):
        more[k[:-5]] = more.get(k[:-5], 0) + len(lst)
      else:
        events.setdefault(k, []).extend(dict(e, _seg=i) for e in lst)
    for k, n in p["alerts"].items():
      alerts[k] = alerts.get(k, 0) + n
    for k, n in p["counts"].items():
      counts[k] = counts.get(k, 0) + n
    for k, s in p["plan_source"].items():
      plan_source[k] = plan_source.get(k, 0.0) + s
    last.update(p["last"])
    car = p["car"] or car
    lat_controller = p["lat_controller"] or lat_controller

  # one hard brake / close call across a segment's end is one event
  for kind, worst in (("hard_brake", "min_accel"), ("close_call", "ttc_s")):
    merged: list[dict] = []
    for e in events.get(kind, []):
      if merged and e["t"] - merged[-1]["t"] <= HARD_BRAKE_GAP + 1.0 and (merged[-1].get("_seg") != e.get("_seg")):
        if e[worst] is not None and (merged[-1][worst] is None or e[worst] < merged[-1][worst]):
          merged[-1][worst] = e[worst]
        continue
      merged.append(e)
    events[kind] = merged
  for lst in events.values():
    for e in lst:
      e.pop("_seg", None)

  def count(kind):
    return len(events.get(kind, [])) + more.get(kind, 0)

  bands = [_band(float(k)) for k in kph]
  bands = np.array(bands, dtype=np.int8) if len(bands) else np.zeros(0, np.int8)

  long_mask = lon > 0.5
  long_bands = {}
  for i, name in enumerate(band_names()):
    m = long_mask & (bands == i) & np.isfinite(err)
    if m.sum() < 5:
      continue
    long_bands[name] = {"seconds": _r(float(dt[m].sum()), 0), "accel_error_mean": _r(float(err[m].mean())),
                        "accel_error_abs_mean": _r(float(np.abs(err[m]).mean())),
                        "request_max": _r(float(req[m].max())), "request_min": _r(float(req[m].min())),
                        "accel_max": _r(float(a[m].max())), "accel_min": _r(float(a[m].min()))}
  gaps = gap[np.isfinite(gap)]
  stops = events.get("stop", [])
  stop_leads = [s["lead_m"] for s in stops if s["lead_m"] is not None]
  starts = [s["delay_s"] for s in events.get("start", [])]

  lat_mask = np.isfinite(lat_err)
  lat_bands = {}
  for i, name in enumerate(band_names()):
    m = lat_mask & (bands == i)
    if m.sum() < 5:
      continue
    e = lat_err[m]
    lat_bands[name] = {"seconds": _r(float(dt[m].sum()), 0), "lat_accel_error_mean": _r(float(e.mean()), 3),
                       "lat_accel_error_abs_mean": _r(float(np.abs(e).mean()), 3),
                       "lat_accel_error_p95_abs": _pct(np.abs(e), 95)}
  curves = {}
  for name, m in (("left", lat_mask & (des_lat > CURVE_LAT_ACCEL)), ("right", lat_mask & (des_lat < -CURVE_LAT_ACCEL))):
    if m.sum() >= 5:
      curves[name] = {"seconds": _r(float(dt[m].sum()), 0), "desired_lat_accel_mean": _r(float(des_lat[m].mean())),
                      "lat_accel_error_mean": _r(float(lat_err[m].mean()), 3),
                      "lat_accel_error_abs_mean": _r(float(np.abs(lat_err[m]).mean()), 3)}

  lat_seconds = float(dt[lat_mask].sum())
  return {
    "car": car,
    "drive": {
      "minutes": _r(float(dt.sum()) / 60, 1), "km": _r(float((v * dt).sum()) / 1000, 1),
      "engaged_minutes": _r(float(dt[en > 0.5].sum()) / 60, 1),
      "long_minutes": _r(float(dt[long_mask].sum()) / 60, 1), "lat_minutes": _r(float(dt[lat_on > 0.5].sum()) / 60, 1),
      "max_kph": _r(float(kph.max()), 0) if len(kph) else None,
      "disengagements": count("disengage"), "disengage_events": events.get("disengage", []),
      "alerts": dict(sorted(alerts.items(), key=lambda kv: -kv[1])[:30]),
    },
    "long": {
      "accel_by_speed_kph": long_bands,
      "hard_brakes": count("hard_brake"), "hard_brake_events": events.get("hard_brake", []),
      "request_jerk_over_2_5_seconds": _r(counts.get("request_jerk_samples", 0) * SAMPLE_DT, 1),
      "stops": count("stop"), "stop_lead_m": {"median": _pct(stop_leads, 50), "min": _r(min(stop_leads), 1) if stop_leads else None},
      "stop_events": stops,
      "starts_behind_lead": len(starts), "start_delay_s": {"median": _pct(starts, 50), "max": _r(max(starts), 1) if starts else None},
      "start_events": events.get("start", []),
      "time_gap_s": {"p10": _pct(gaps, 10), "median": _pct(gaps, 50), "p90": _pct(gaps, 90)},
      "close_calls": count("close_call"), "close_call_events": events.get("close_call", []),
      "gas_overrides": counts.get("gas_override", 0),
      "plan_source_minutes": {k: _r(s / 60, 1) for k, s in sorted(plan_source.items(), key=lambda kv: -kv[1])},
    },
    "lat": {
      "controller": lat_controller, "minutes": _r(lat_seconds / 60, 1),
      "by_speed_kph": lat_bands, "curves": curves,
      "saturated_seconds": _r(float(dt[sat > 0.5].sum()), 1), "saturated_onsets": counts.get("saturated", 0),
      "steer_override_seconds": _r(float(dt[steer > 0.5].sum()), 1), "steer_overrides": counts.get("steer_override", 0),
      "blinker_onsets": counts.get("lane_change_blinker", 0),
      "learned": last,
    },
  }


def settings_snapshot(rows: list[dict], params) -> dict:
  def pstr(k):
    try:
      v = params.get(k)
    except Exception:
      return None
    if isinstance(v, bytes):
      v = v.decode("utf-8", "replace")
    return None if v is None else (v if isinstance(v, str) else str(v))

  def row(r):
    out = {"key": r["key"], "title": r.get("title"), "group": r.get("group"), "value": r.get("value"),
           "default": r.get("default")}
    if r.get("kind") == "choice":
      out["choices"] = {str(v): name for v, name in r.get("choices", [])}
    elif r.get("kind") == "stepper":
      out.update(min=r.get("min"), max=r.get("max"), unit=r.get("unit"))
    return {k: v for k, v in out.items() if v is not None}

  out = {"panels": [row(r) for r in rows],
         "long_params": {k: pstr(k) for k in LONG_PARAMS}, "ntune": {}}
  try:
    for name in sorted(os.listdir(NTUNE_DIR)):
      if name.endswith(".json"):
        try:
          with open(os.path.join(NTUNE_DIR, name), encoding="utf-8") as f:
            out["ntune"][name[:-5]] = json.load(f)
        except (OSError, ValueError):
          pass
  except OSError:
    pass
  return out


def pick_routes(all_routes: list[dict], route: str | None, day: str | None) -> list[dict]:
  if route:
    return [r for r in all_routes if r["route"] == route]
  day = day or time.strftime("%Y-%m-%d", time.localtime())  # the phone's local date
  return [r for r in all_routes if time.strftime("%Y-%m-%d", time.localtime(r["start"] + 60)) == day]


def summarize(selected: list[dict], root: str, reader_fn, prefer: str = "qlog") -> dict:
  order = ("rlog.zst", "rlog", "rlog.bz2", "qlog.zst", "qlog", "qlog.bz2") if prefer == "rlog" else \
          ("qlog.zst", "qlog", "qlog.bz2", "rlog.zst", "rlog", "rlog.bz2")
  drives = []
  for r in sorted(selected, key=lambda r: r["start"]):
    parts = []
    used = set()
    skipped = 0
    for seg in r["segments"]:
      names = {f["name"] for f in seg["files"]}
      name = next((n for n in order if n in names), None)
      if name is None:
        continue
      try:
        parts.append(read_segment(os.path.join(root, seg["name"], name), seg["n"] * 60.0, reader_fn))
        used.add(name.split(".")[0])
      except Exception:  # a damaged segment (power cut): left out, counted
        skipped += 1
    d = combine(parts)
    d.update(route=r["route"], start=time.strftime("%Y-%m-%d %H:%M", time.localtime(r["start"] + 60)),
             segments=len(parts), skipped_segments=skipped, log=sorted(used))
    drives.append(d)
  return {"about": ABOUT, "drives": drives}
