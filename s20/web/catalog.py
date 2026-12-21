"""The settings GC web shows, as the phone's settings screen shows them: the same panels, sections, names, descriptions,
choices, steps and ranges, in Korean.

They are read from the screen's own source (selfdrive/ui/qt/offroad/settings.cc: the Options panel;
hud_panel.cc: the UI / Cruise / ATC / HUD panels) and its Korean translation (selfdrive/ui/translations/main_ko.ts), so
the web and the phone always say the same thing:

  new ParamControl("Key", tr(title), tr(desc), ...)                    on / off
  new HudChoice("Key", tr(title), tr(desc), {labels}, {values})        one of the values
  new HudStepper("Key", tr(title), tr(desc), step, unit, lo, hi)       lo .. hi in steps
  add_toggles({{"Key", tr(title), tr(desc), icon, restart}, ...})      on / off (restart: openpilot restarts onroad)
  addHeader(tr(section))
"""
import os
import re
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OFFROAD = os.path.join(BASE, "selfdrive", "ui", "qt", "offroad")
SOURCES = (os.path.join(OFFROAD, "settings.cc"), os.path.join(OFFROAD, "hud_panel.cc"))
TRANSLATION = os.path.join(BASE, "selfdrive", "ui", "translations", "main_ko.ts")
# the panels that hold settings, by their class (the others are device actions, Wi-Fi, software, tuning)
PANEL_CLASSES = ("CommunityPanel", "UiPanel", "CruisePanel", "NooPanel", "HudPanel")
EXCLUDE = {"DriverCameraOnReverse"}  # the Options panel leaves it out on the phone ROM (no driver camera)
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[(){}\[\],]|[^"(){}\[\],]+', re.S)
ESCAPES = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}
LITERAL = r'"(?:[^"\\]|\\.)*"'


def strip_comments(src: str) -> str:
  """C++ source without // and /* */ comments (string literals kept as they are)"""
  out, i, n = [], 0, len(src)
  while i < n:
    c = src[i]
    if c == '"':
      m = re.compile(LITERAL).match(src, i)
      j = m.end() if m else n
      out.append(src[i:j])
      i = j
    elif src.startswith("//", i):
      j = src.find("\n", i)
      i = n if j < 0 else j
    elif src.startswith("/*", i):
      j = src.find("*/", i + 2)
      i = n if j < 0 else j + 2
    else:
      out.append(c)
      i += 1
  return "".join(out)


def _unquote(literal: str) -> str:
  return re.sub(r"\\(.)", lambda m: ESCAPES.get(m.group(1), m.group(1)), literal[1:-1])


def _args(src: str, start: int) -> list[str]:
  """the top-level arguments of the call or list whose "(" / "{" is at src[start], as source text"""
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
        if "".join(cur).strip() or args:
          args.append("".join(cur).strip())
        return args
    elif t == "," and depth == 1:
      args.append("".join(cur).strip())
      cur = []
      continue
    cur.append(t)
  return args


def _text(arg: str, tr: dict) -> str | None:
  """a string literal, tr("..") (translated) or QString(".."); None for anything else"""
  m = re.fullmatch(r'(tr|QString(?:::fromUtf8)?)?\s*\(?\s*((?:' + LITERAL + r'\s*)+)\)?', arg.strip(), re.S)
  if not m:
    return None
  s = "".join(_unquote(p) for p in re.findall(LITERAL, m.group(2)))
  return tr.get(s, s) if m.group(1) == "tr" else s


def _int(arg: str) -> int | None:
  return int(arg) if re.fullmatch(r"-?\d+", arg.strip()) else None


def translations(path: str = TRANSLATION) -> dict[str, dict[str, str]]:
  """context (class) -> English source -> Korean"""
  out: dict[str, dict[str, str]] = {}
  try:
    root = ET.parse(path).getroot()
  except (OSError, ET.ParseError):
    return out
  for ctx in root.iter("context"):
    name = ctx.findtext("name") or ""
    d = out.setdefault(name, {})
    for msg in ctx.iter("message"):
      src, t = msg.find("source"), msg.find("translation")
      if src is None or t is None or not (t.text or "").strip() or t.get("type") in ("unfinished", "obsolete", "vanished"):
        continue
      d[src.text or ""] = t.text
  return out


def _body(src: str, cls: str) -> str:
  """the body of cls's constructor"""
  m = re.search(cls + r"::" + cls + r"\([^)]*\)\s*:[^{]*\{", src)
  if not m:
    return ""
  depth, i = 0, m.end() - 1
  for j in range(i, len(src)):
    if src[j] == "{":
      depth += 1
    elif src[j] == "}":
      depth -= 1
      if depth == 0:
        return src[i:j + 1]
  return src[i:]


def panel_names(src: str, tr: dict) -> list[tuple[str, str]]:
  """(class, shown name) in the sidebar's order (SettingsWindow's panels.append)"""
  out = []
  for m in re.finditer(r"panels\.append\(\{\s*(tr\(" + LITERAL + r"\)|" + LITERAL + r")\s*,\s*new\s+(\w+)\(", src):
    out.append((m.group(2), _text(m.group(1), tr) or m.group(2)))
  return out


def parse_panel(body: str, panel: str, tr: dict) -> list[dict]:
  calls = r"new (ParamControl|HudChoice|HudStepper)\(|addHeader\(|add_toggles\(\{|restartOnChange\("
  rows, section, restart = [], "", set()
  for m in re.finditer(r'restartOnChange\(\s*\w+\s*,\s*"(\w+)"\s*\)', body):
    restart.add(m.group(1))
  for m in re.finditer(calls, body):
    head = m.group(0)
    group = panel + (" · " + section if section else "")
    if head.startswith("addHeader"):
      args = _args(body, m.end() - 1)
      section = (_text(args[0], tr) if args else None) or section
      continue
    if head.startswith("restartOnChange"):
      continue
    if head.startswith("add_toggles"):
      for t in re.finditer(r"\{", body[m.end():m.end() + _block_end(body, m.end() - 1)]):
        args = _args(body, m.end() + t.start())
        if len(args) < 5 or _text(args[0], {}) is None:
          continue
        key = _text(args[0], {})
        rows.append({"key": key, "title": _text(args[1], tr) or key, "desc": _text(args[2], tr) or "",
                     "group": group, "kind": "bool", "restart": args[4].strip() == "true"})
      continue
    kind = m.group(1)
    args = _args(body, m.end() - 1)
    key = _text(args[0], {}) if args else None
    if key is None or len(args) < 3:
      continue
    row = {"key": key, "title": _text(args[1], tr) or key, "desc": _text(args[2], tr) or "", "group": group}
    if kind == "ParamControl":
      row.update(kind="bool", restart=key in restart)
    elif kind == "HudChoice":
      if len(args) < 5:
        continue
      labels = [_text(a, tr) or a for a in _args(args[3], 0)]
      values = [_int(a) for a in _args(args[4], 0)]
      if None in values or len(labels) != len(values):
        continue
      row.update(kind="choice", choices=[[v, s] for v, s in zip(values, labels, strict=True)])
    else:  # HudStepper(key, title, desc, step, unit, lo, hi)
      if len(args) < 7 or None in (_int(args[3]), _int(args[5]), _int(args[6])):
        continue
      row.update(kind="stepper", step=max(1, _int(args[3])), unit=_text(args[4], tr) or "",
                 min=_int(args[5]), max=_int(args[6]))
    rows.append(row)
  return rows


def _block_end(src: str, start: int) -> int:
  """length from src[start] ("{" of add_toggles({) to its closing brace"""
  depth = 0
  for m in TOKEN.finditer(src, start):
    t = m.group(0)
    if t == "{":
      depth += 1
    elif t == "}":
      depth -= 1
      if depth == 0:
        return m.end() - start
  return len(src) - start


def parse(sources: dict[str, str], ko: dict[str, dict[str, str]]) -> list[dict]:
  """every setting of the settings panels, in the sidebar's order then the panel's"""
  srcs = {p: strip_comments(s) for p, s in sources.items()}
  joined = "\n".join(srcs.values())
  names = dict(panel_names(joined, ko.get("SettingsWindow", {})))
  order = [c for c, _ in panel_names(joined, {})]
  rows, seen = [], set()
  for cls in sorted(PANEL_CLASSES, key=lambda c: order.index(c) if c in order else len(order)):
    body = next((b for b in (_body(s, cls) for s in srcs.values()) if b), "")
    for row in parse_panel(body, names.get(cls, cls), ko.get(cls, {})):
      if row["key"] in seen or row["key"] in EXCLUDE:
        continue
      seen.add(row["key"])
      rows.append(row)
  return rows


_cache: tuple[tuple, list[dict]] | None = None


def screen_rows(sources=SOURCES, translation: str = TRANSLATION) -> list[dict]:
  """parse() of the screen's source, again only when a file changed (an update)"""
  global _cache
  try:
    stamp = tuple(os.path.getmtime(p) for p in (*sources, translation))
  except OSError:
    return []
  if _cache is None or _cache[0] != stamp:
    texts = {}
    for p in sources:
      with open(p, encoding="utf-8") as f:
        texts[p] = f.read()
    _cache = (stamp, parse(texts, translations(translation)))
  return _cache[1]


def remote_names(path: str = SOURCES[1], translation: str = TRANSLATION) -> tuple[list, list]:
  """the remote's functions and press types as the ATC panel's learning dialog lists them: [[value, name], ...]"""
  try:
    with open(path, encoding="utf-8") as f:
      src = strip_comments(f.read())
  except OSError:
    return [], []
  tr = translations(translation).get("NooPanel", {})
  out = {}
  for box in ("actions", "gestures"):
    out[box] = [[_unquote(v), tr.get(_unquote(t), _unquote(t))]
                for t, v in re.findall(box + r"->addItem\(tr\((" + LITERAL + r")\),\s*(" + LITERAL + r")\)", src)]
  # the functions as a table the dialog adds in a loop: remoteActions[] = {{tr("name"), "value"}, ...};
  table = re.search(r"remoteActions\[\]\s*=\s*\{(.*?)\};", src, re.S)
  if table:
    out["actions"] += [[_unquote(v), tr.get(_unquote(t), _unquote(t))]
                       for t, v in re.findall(r"\{\s*tr\((" + LITERAL + r")\),\s*(" + LITERAL + r")\s*\}", table.group(1))]
  return out["actions"], out["gestures"]
