"""The settings GC web shows, with the S20 screen app's own names, descriptions, sections, steps, units and choices.

They are read from the app's source (s20/ui/app/src/ai/s20/ui/SettingsView.java: section / toggleRow / choiceRow /
extraToggle / extraChoice / extraStepper calls), so the web and the S20 screen always say the same thing. What may be
changed and to which values is not taken from there: that is the settings bridge's (s20/ui/settings_bridge.py) and
params_extra's ranges, the same rules the S20 screen's changes go through."""
import os
import re

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "ui", "app", "src", "ai", "s20", "ui", "SettingsView.java")
# the screen app's panels (SettingsView.PANELS) by the method that fills them
PANELS = {"device": "장치", "brightness": "장치", "network": "네트워크", "toggles": "토글", "software": "소프트웨어",
          "developer": "소프트웨어", "uiSettings": "UI 설정", "steering": "조향", "cruise": "크루즈", "longitudinal": "롱컨",
          "naviMap": "네비MAP", "navi": "네비MAP", "curve": "네비MAP", "hud": "네비MAP", "noo": "NOO", "s20": "S20"}
CALLS = ("section", "toggleRow", "choiceRow", "extraToggle", "extraChoice", "extraStepper")
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[(){}\[\],]|[^"\'(){}\[\],]+', re.S)
ESCAPES = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}


def _unquote(literal: str) -> str:
  body = literal[1:-1]
  return re.sub(r"\\(.)", lambda m: ESCAPES.get(m.group(1), m.group(1)), body)


def _args(src: str, start: int) -> list[str]:
  """the top-level arguments of the call whose "(" is at src[start], as source text"""
  args, depth, cur = [], 0, []
  for m in TOKEN.finditer(src, start):
    t = m.group(0)
    if t in "([{":
      depth += 1
      if depth == 1:
        continue
    elif t in ")]}":
      depth -= 1
      if depth == 0:
        args.append("".join(cur).strip())
        return args
    elif t == "," and depth == 1:
      args.append("".join(cur).strip())
      cur = []
      continue
    cur.append(t)
  return args


def _text(arg: str) -> str | None:
  """a string literal or literals joined with +, else None"""
  parts = TOKEN.findall(arg)
  lits = [p for p in parts if p.startswith('"')]
  rest = "".join(p for p in parts if not p.startswith('"'))
  if not lits or rest.replace("+", "").strip():
    return None
  return "".join(_unquote(p) for p in lits)


def _strings(arg: str) -> list[str]:
  return [_unquote(p) for p in TOKEN.findall(arg) if p.startswith('"')]


def _ints(arg: str) -> list[int]:
  return [int(n) for n in re.findall(r"-?\d+", arg.split("{", 1)[-1])]


def _int(arg: str) -> int | None:
  return int(arg) if re.fullmatch(r"-?\d+", arg.strip()) else None


def _format(arg: str) -> dict | None:
  """n -> String.format(Locale.US, "%.1f m", n / 10.0): the shown value is pattern % (n / div)"""
  m = re.search(r'"([^"]*%[^"]*)"\s*,\s*n\s*/\s*([0-9.]+)', arg)
  if m:
    return {"pattern": _unquote('"' + m.group(1) + '"'), "div": float(m.group(2))}
  m = re.search(r'n\s*\+\s*("(?:[^"\\]|\\.)*")', arg)
  if m:
    return {"pattern": "%d" + _unquote(m.group(1)).replace("%", "%%"), "div": 1.0}
  return None


def parse(src: str) -> list[dict]:
  marks = [(m.start(), "method", m.group(1)) for m in re.finditer(r"private void (\w+)\(\)\s*\{", src)]
  marks += [(m.end() - 1, "call", m.group(1)) for m in re.finditer(r"\b(" + "|".join(CALLS) + r")\(", src)]
  rows, seen = [], set()
  panel, section = "기타", ""
  for pos, kind, name in sorted(marks):
    if kind == "method":
      if name in PANELS:
        panel, section = PANELS[name], ""
      continue
    args = _args(src, pos)
    if name == "section":
      s = _text(args[0]) if args else None
      if s is not None:
        section = s
      continue
    if len(args) < 3:
      continue
    key, title = _text(args[0]), _text(args[1])
    if key is None or title is None or key in seen:
      continue  # the helpers' own definitions and calls (identifiers, not literals), or a key shown twice
    seen.add(key)
    row = {"key": key, "title": title, "desc": _text(args[2]) or " ".join(_strings(args[2])),
           "group": panel + (" · " + section if section else "")}
    if name == "toggleRow":
      row["kind"] = "bool"
    elif name == "choiceRow":
      row.update(kind="int", choices=[[i, s] for i, s in enumerate(_strings(args[3]))] if len(args) > 3 else [])
    elif name == "extraToggle":
      row["kind"] = "toggle"
    elif name == "extraChoice":
      labels, values = (_strings(args[3]), _ints(args[4])) if len(args) > 4 else ([], [])
      row.update(kind="choice", choices=[[v, s] for v, s in zip(values, labels, strict=False)])
    else:  # extraStepper(key, title, desc, step, unit | lo, hi, fmt, label)
      row.update(kind="stepper", step=max(1, _int(args[3]) or 1) if len(args) > 3 else 1)
      if len(args) > 4 and _text(args[4]) is not None:
        row["format"] = {"pattern": "%d" + _text(args[4]).replace("%", "%%"), "div": 1.0}
      elif len(args) > 6:
        fmt = _format(args[6])
        if fmt:
          row["format"] = fmt
    rows.append(row)
  # in the screen's panel order (the methods are not in that order in the file)
  order = panel_order(src)
  return sorted(rows, key=lambda r: order.get(r["group"].split(" · ")[0], len(order)))


def panel_order(src: str) -> dict[str, int]:
  """the screen app's sidebar (SettingsView.PANELS): panel name -> its place"""
  m = re.search(r"String\[\]\s+PANELS\s*=\s*\{", src)
  names = _strings(src[m.end() - 1:src.index("}", m.end())]) if m else []
  return {n: i for i, n in enumerate(names)}


# extra settings the screen app does not show: (title, description, value format)
EXTRA_INFO = {
  "AutoNaviSpeedBumpTime": ("과속방지턱 도착 시간", "방지턱 몇 초 전에 방지턱 속도가 되게 줄일지 (2 이상일 때 사용)", "%d초"),
  "AutoNaviSpeedReleaseDist": ("카메라 제한 해제 거리", "단속 카메라 몇 m 앞에서 제한을 풀지 (0: 카메라 지점)", "%d m"),
  "PrevCruiseGap": ("차간 거리 단계", "GAP 버튼 단계 (1~4, 클러스터 막대 수)", "%d단계"),
}

_cache: tuple[float, list[dict]] | None = None


def screen_rows(path: str = SOURCE) -> list[dict]:
  """parse() of the screen app's source, again only when the file changed (an update)"""
  global _cache
  try:
    mtime = os.path.getmtime(path)
  except OSError:
    return []
  if _cache is None or _cache[0] != mtime:
    with open(path, encoding="utf-8") as f:
      _cache = (mtime, parse(f.read()))
  return _cache[1]


def catalog(bridge_values: dict, path: str = SOURCE) -> list[dict]:
  """the rows the web may change, in the screen app's order, each with its range, default and current value; extra
  settings the screen app does not show come last under 기타 (EXTRA_INFO's names)"""
  from s20.navi import params_extra
  from s20.ui import settings_bridge as sb

  out = []
  listed = set()
  for row in screen_rows(path):
    key = row["key"]
    if row["kind"] == "bool" and key in sb.BOOL_KEYS:
      r = dict(row, min=0, max=1, op="put_bool", restart=key in sb.RESTART_KEYS)
    elif row["kind"] == "int" and key in sb.INT_KEYS:
      lo, hi = sb.INT_KEYS[key]
      r = dict(row, min=lo, max=hi, op="put_int")
    elif row["kind"] in ("toggle", "choice", "stepper") and key in params_extra.DEFAULTS:
      lo, hi = params_extra.RANGES[key]
      r = dict(row, min=lo, max=hi, op="put_extra", default=params_extra.DEFAULTS[key])
    else:
      continue
    v = bridge_values.get(key)
    r["value"] = int(v) if isinstance(v, (bool, int)) else v
    out.append(r)
    listed.add(key)
  for key, (title, desc, fmt) in EXTRA_INFO.items():  # not on the screen; only these, never a bare key
    if key in listed or key not in params_extra.DEFAULTS:
      continue
    lo, hi = params_extra.RANGES[key]
    out.append({"key": key, "title": title, "desc": desc, "group": "기타", "kind": "stepper", "step": 1,
                "format": {"pattern": fmt, "div": 1.0}, "min": lo, "max": hi, "op": "put_extra",
                "default": params_extra.DEFAULTS[key], "value": bridge_values.get(key)})
  return out


def remote_actions(path: str = SOURCE) -> list[list[str]]:
  """the Bluetooth remote's functions and their names, as the screen app lists them (REMOTE_ACTIONS / REMOTE_NAMES)"""
  try:
    with open(path, encoding="utf-8") as f:
      src = f.read()
  except OSError:
    return []
  found = {}
  for name in ("REMOTE_ACTIONS", "REMOTE_NAMES"):
    m = re.search(name + r"\s*=\s*\{", src)
    found[name] = _strings(src[m.end() - 1:src.index("}", m.end())]) if m else []
  return [[a, n] for a, n in zip(found["REMOTE_ACTIONS"], found["REMOTE_NAMES"], strict=False)]
