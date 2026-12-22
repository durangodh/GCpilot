"""GC web voice commands (the GC web app's microphone): what the phone's own speech recognizer heard, up to 5
candidates, turned into opening a menu, finding a setting and reading its value, or changing it.

  "차선변경 시작 찾아줘"               the setting, opened, and its value read out
  "차선변경 시작 넛지로 바꿔줘"        changed (driving too, as on the screen), "밝기 올려줘" one step
  "가속 찾아줘" -> "두 번째 거 켜줘"   a numbered list, then a number from it ("그거" when it found one)
  "로그 열어줘", "카메라 켜줘"         a menu

A change needs one setting by its name, a value it can take and no other
candidate that hears another value for it. Settings that restart openpilot are changed on the screen only."""
import re

PAGES = (("drive", "주행|운전|상태|홈"), ("settings", "설정|세팅"), ("tools", "도구|업데이트|소프트웨어"),
         ("records", "기록|로그|주행로그|주행기록|녹화|화면녹화"), ("terminal", "터미널"))
PAGE_TAIL = r"(?:화면|메뉴|탭|페이지|창)?(?:을|를|으로|로|에)?(?:좀)?"
POLITE = r"(?:줘|주세요|줄래|봐|요)?"
CAMERA = "카메라|전방카메라|앞카메라|영상"
HELP = re.compile(r"도움말|도와줘|뭐할수있|무슨말|명령어|사용법")
FIND = re.compile(r"찾아|검색|알려|뭐야|얼마|어때|보여|열어|확인")
CHANGE = re.compile(r"바꿔|바꾸|변경|맞춰|설정해|해줘|해주세요|하자|해$|켜|켬|꺼|끄|끔|올려|내려|늘려|줄여|높여|낮춰|으로$|로$")
UP = re.compile(r"올려|늘려|높여|키워")
DOWN = re.compile(r"내려|줄여|낮춰")
ON = re.compile(r"켜|켬|on")
OFF = re.compile(r"꺼|끄|끔|off")
ORDINAL = re.compile(r"(첫|한|두|둘|세|셋|네|넷|다섯|여섯|일곱|여덟|아홉|열|\d{1,2})번째?(?:거|것|항목|설정)?")
ORDINALS = {"첫": 1, "한": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7,
            "여덟": 8, "아홉": 9, "열": 10}
THAT = re.compile(r"^(?:그거|이거|그것|이것|그설정|이설정)")
PARTICLE = re.compile(r"^(?:을|를|은|는|이|가|의|도|값을|값은|값)")
FIND_TAIL = re.compile(r"(?:설정)?(?:을|를|은|는|이|가)?(?:좀)?(?:찾아|검색해|검색|알려|보여|열어|확인해|확인)\S*$|(?:뭐야|얼마야|어때)\S*$")
DIGITS = re.compile(r"(마이너스|-)?(\d+(?:\.\d+)?)")
KOREAN = re.compile(r"(마이너스)?([영공일이삼사오육륙칠팔구십백천]+)(?=으로|로|만큼|퍼센트|%|킬로|km|미터|m|초|도|에서|$)")
KDIGITS = {"영": 0, "공": 0, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "륙": 6, "칠": 7, "팔": 8, "구": 9}
KUNITS = {"십": 10, "백": 100, "천": 1000}
SPELLINGS = ((re.compile(r"깜박"), "깜빡"), (re.compile(r"엑셀|액셀"), "악셀"))  # as a recognizer may write them
SPOKEN_UNITS = {"km/h": "킬로", "m": "미터", "%": "퍼센트", "초": "초"}
MAX_LIST = 9
HELP_TEXT = ("이렇게 말해 보세요. 차선변경 시작 찾아줘. 차선변경 시작 넛지로 바꿔줘. 밝기 올려줘. 로그 열어줘. 카메라 켜줘. " +
             "오파가 다시 시작되는 설정은 화면에서 바꾸세요.")


def norm(s: str) -> str:
  """lower case without spaces and punctuation (a dot between digits stays)"""
  s = re.sub(r"[\s,!?~·\"'()/_:;]", "", str(s).lower())
  for spelling, same in SPELLINGS:
    s = spelling.sub(same, s)
  return re.sub(r"(?<!\d)\.|\.(?!\d)", "", s)


def names(row: dict) -> list[str]:
  """the row's title as it can be said: whole, and without its bracketed note"""
  out = [norm(row["title"]), norm(re.sub(r"\(.*?\)", "", row["title"]))]
  return [n for i, n in enumerate(out) if n and n not in out[:i]]


def korean_number(s: str) -> int | None:
  """Sino-Korean numerals: 이백사십 240, 십오 15, 영 0 (None when they do not read as one number)"""
  total, digit, last = 0, None, 10 ** 9
  for ch in s:
    if ch in KDIGITS:
      if digit is not None:
        return None
      digit = KDIGITS[ch]
    elif ch in KUNITS:
      if KUNITS[ch] >= last:
        return None
      total += (1 if digit is None else digit) * KUNITS[ch]
      digit, last = None, KUNITS[ch]
    else:
      return None
  return total + (digit or 0)


def number(rest: str) -> float | None:
  m = DIGITS.search(rest)
  if m:
    return (-1 if m.group(1) else 1) * float(m.group(2))
  for text in (rest, PARTICLE.sub("", rest)):
    m = KOREAN.search(text)
    if m:
      n = korean_number(m.group(2))
      if n is not None:
        return -n if m.group(1) else n
  return None


def spoken_unit(unit: str) -> str:
  u = unit.strip()
  return SPOKEN_UNITS.get(u, "" if u in ("m/s²", "×0.1°") else u)


def show(row: dict, value) -> str:
  """a value as it is read out"""
  if value is None:
    return "미설정"
  if row["kind"] == "bool":
    return "켜짐" if value else "꺼짐"
  for v, label in row.get("choices") or []:
    if v == value:
      return re.sub(r"(\d)s$", r"\1초", label)
  return f"{value}{spoken_unit(row.get('unit', ''))}"


def label_number(label: str) -> float | None:
  m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*s?", label.strip())
  return float(m.group(1)) if m else None


def choices_said(row: dict) -> str:
  return ", ".join(show(row, v) for v, _ in row["choices"])


def value_of(row: dict, rest: str) -> tuple[int | None, str]:
  """the value the rest of the sentence gives the row, or None and what to say"""
  rest = PARTICLE.sub("", rest) if not number(rest) else rest
  if row["kind"] == "bool":
    on, off = bool(ON.search(rest)), bool(OFF.search(rest))
    if on != off:
      return int(on), ""
    return None, f"{row['title']}: 켜 또는 꺼라고 말해 주세요."
  if row["kind"] == "choice":
    said = [(len(norm(label)), v) for v, label in row["choices"] if norm(label) and norm(label) in rest]
    if said:
      said.sort(reverse=True)
      if len(said) > 1 and said[0][0] == said[1][0] and said[0][1] != said[1][1]:
        return None, f"{row['title']}: 어느 값인지 모르겠어요. 고를 수 있는 값: {choices_said(row)}."
      return said[0][1], ""
    n = number(rest)
    if n is not None:
      for v, label in row["choices"]:
        if label_number(label) == n:
          return v, ""
    labels = {norm(label): v for v, label in row["choices"]}
    if ON.search(rest) and not OFF.search(rest) and "켬" in labels:
      return labels["켬"], ""
    if OFF.search(rest) and not ON.search(rest) and "끔" in labels:
      return labels["끔"], ""
    return None, f"{row['title']}: 고를 수 있는 값은 {choices_said(row)}예요."
  # stepper
  n = number(rest)
  current = row["value"] if row.get("value") is not None else row.get("default")
  up, down = bool(UP.search(rest)), bool(DOWN.search(rest))
  if up != down:
    if current is None:
      return None, f"{row['title']}: 지금 값을 몰라서 바꿀 값을 숫자로 말해 주세요."
    by = abs(n) if n is not None and "만큼" in rest else row.get("step") or 1
    n = current + (by if up else -by)
  if n is None:
    return None, f"{row['title']}: 바꿀 값을 숫자로 말해 주세요."
  if n != int(n):
    return None, f"{row['title']}: 정수로 말해 주세요."
  n = int(n)
  if not row["min"] <= n <= row["max"]:
    return None, f"{row['title']}: {show(row, row['min'])}에서 {show(row, row['max'])} 사이로 말해 주세요."
  return n, ""


def by_name(n: str, rows: list[dict]) -> tuple[dict | None, str, bool]:
  """the row whose name the sentence says (the longest), the sentence without it, and whether two say as much"""
  hits = []
  for r in rows:
    for name in names(r):
      if name in n:
        hits.append((len(name), r["key"], name, r))
  if not hits:
    return None, n, False
  hits.sort(key=lambda h: -h[0])
  top = hits[0]
  tie = any(h[0] == top[0] and h[1] != top[1] for h in hits[1:])
  return top[3], n.replace(top[2], "", 1), tie


def search(word: str, rows: list[dict]) -> list[dict]:
  if not word:
    return []
  titles = [r for r in rows if any(word in name for name in names(r))]
  return titles + [r for r in rows if r not in titles and (word in norm(r.get("desc", "")) or word in norm(r.get("group", "")))]


def parse(text: str, rows: list[dict], last: list[str]) -> dict:
  """one candidate as a command: {"kind": help / page / camera / find / change / unknown, ...}"""
  n = norm(text)
  if not n:
    return {"kind": "unknown"}
  if HELP.search(n):
    return {"kind": "help"}
  m = re.fullmatch(rf"(?:{CAMERA}){PAGE_TAIL}(켜|꺼|끄|닫아|열어|보여|띄워|봐){POLITE}", n)
  if m:
    return {"kind": "camera", "on": m.group(1) not in ("꺼", "끄", "닫아")}
  for page, words in PAGES:
    if re.fullmatch(rf"(?:{words}){PAGE_TAIL}(?:열어|보여|띄워|가|이동|봐){POLITE}", n):
      return {"kind": "page", "page": page}
  by_key = {r["key"]: r for r in rows}
  row, rest, tie = by_name(n, rows)
  if tie:
    return {"kind": "unknown", "say": "이름이 비슷한 설정이 여러 개예요. 설정 이름을 정확히 말해 주세요."}
  if row is None:
    listed = [by_key[k] for k in last if k in by_key]
    m = ORDINAL.search(n)
    if m and listed:
      i = ORDINALS.get(m.group(1)) or int(m.group(1))
      if not 1 <= i <= len(listed):
        return {"kind": "unknown", "say": f"{len(listed)}번까지 있어요."}
      row, rest = listed[i - 1], n.replace(m.group(0), "", 1)
    elif THAT.search(n) and listed:
      if len(listed) > 1:
        return {"kind": "unknown", "say": f"몇 번째 설정인지 말해 주세요. {len(listed)}번까지 있어요."}
      row, rest = listed[0], THAT.sub("", n, count=1)
  if row is None:
    word = FIND_TAIL.sub("", n)
    word = re.sub(r"설정$", "", word) or word
    found = search(word, rows)
    if not found:
      return {"kind": "unknown", "say": "그런 설정을 찾지 못했어요."}
    titled = any(word in name for name in names(found[0]))  # else only descriptions say it
    return {"kind": "find", "rows": found[:MAX_LIST], "count": len(found), "titled": titled}
  if CHANGE.search(rest) and not (FIND.search(rest) and not re.search(r"\d|켜|꺼|끄|올려|내려|늘려|줄여", rest)):
    value, why = value_of(row, rest)
    return {"kind": "change", "row": row, "value": value, "say": why}
  return {"kind": "find", "rows": [row], "count": 1, "titled": True}


def why_not(row: dict, state: dict) -> str:
  """why a voice change cannot be made now ('' when it can)"""
  if row.get("restart"):
    return f"{row['title']}: 바꾸면 오파가 다시 시작돼서 화면에서만 바꿀 수 있어요."
  return ""


def apply(settings, key, value) -> tuple[bool, dict | None, dict | None, str]:
  """a voice change by the setting's key (the remote's second press): ok, the row before and after, why not"""
  with settings.lock:
    row = next((r for r in settings.rows() if r["key"] == key), None)
    if row is None:
      return False, None, None, "그런 설정이 없어요."
    state = settings.state.get()
    why = why_not(row, state)
    if not why and (type(value) is not int or not settings.valid(row, value)):
      why = f"{row['title']}: 고를 수 없는 값이에요."
    if not why:
      ok, why = settings._set(row, value, state)
    if why:
      return False, row, None, why
    return True, row, next((r for r in settings.rows() if r["key"] == key), row), ""


def handle(settings, texts, last=None, change=True) -> dict:
  """the answer to what was heard: what to say, the menu / setting to show and the command's kind; with change False a
  change that could be made comes back as a proposal (the remote applies it on its next press)"""
  texts = [t for t in (texts or []) if isinstance(t, str) and t.strip()][:5]
  last = [k for k in (last or []) if isinstance(k, str)][:MAX_LIST]
  if not texts:
    return {"kind": "unknown", "say": "못 알아들었어요. 다시 말해 주세요."}
  with settings.lock:
    rows = settings.rows()
    commands = [parse(t, rows, last) for t in texts]
    i = next((i for i, c in enumerate(commands) if c["kind"] != "unknown"), 0)
    cmd, heard = commands[i], texts[i]
    kind = cmd["kind"]
    out = {"heard": heard, "kind": kind}
    if kind == "unknown":
      return out | {"say": cmd.get("say") or "못 알아들었어요. 도움말이라고 말하면 할 수 있는 말을 알려 드려요."}
    if kind == "help":
      return out | {"say": HELP_TEXT}
    if kind == "page":
      return out | {"page": cmd["page"], "say": "열었어요."}
    if kind == "camera":
      return out | {"page": "drive", "camera": cmd["on"], "say": "카메라를 켰어요." if cmd["on"] else "카메라를 껐어요."}
    if kind == "find":
      found = cmd["rows"]
      keys = [r["key"] for r in found]
      out["titled"] = cmd["titled"]
      if len(found) == 1:
        r = found[0]
        say = f"{r['title']}, 지금 {show(r, r['value'])}."
        if r["kind"] == "stepper":
          say += f" {show(r, r['min'])}에서 {show(r, r['max'])}까지예요."
        elif r["kind"] == "choice":
          say += f" 고를 수 있는 값: {choices_said(r)}."
        return out | {"page": "settings", "keys": keys, "list": keys, "rows": found, "say": say}
      named = ", ".join(f"{j + 1}번 {r['title']}" for j, r in enumerate(found[:3]))
      more = f" 처음 {len(found)}개만 보여요." if cmd["count"] > len(found) else ""
      return out | {"page": "settings", "keys": keys, "list": keys, "rows": found,
                    "say": f"{cmd['count']}개 찾았어요. {named}.{more} 번호로 말하면 그 설정을 바꿀 수 있어요."}
    # change
    row = cmd["row"]
    out |= {"page": "settings", "keys": [row["key"]], "list": [row["key"]]}
    if cmd["value"] is None:
      return out | {"say": cmd["say"]}
    state = settings.state.get()
    why = why_not(row, state)
    if why:
      return out | {"say": why}
    for other in commands:
      if other["kind"] == "change" and other["row"]["key"] == row["key"] and other["value"] not in (None, cmd["value"]):
        return out | {"say": "값을 다르게 알아들었어요. 다시 또박또박 말해 주세요."}
    if row["value"] == cmd["value"]:
      return out | {"say": f"이미 그 값이에요. {row['title']}, {show(row, row['value'])}."}
    if not change:
      return out | {"proposal": {"key": row["key"], "title": row["title"], "value": cmd["value"],
                                 "shown": show(row, cmd["value"]), "kind": row["kind"]},
                    "say": f"{row['title']}, {show(row, cmd['value'])}로 바꿀까요?"}
    if row.get("locked"):
      return out | {"say": f"{row['title']}: 잠긴 설정입니다."}
    ok, why = settings._set(row, cmd["value"], state)
    if not ok:
      return out | {"say": why}
    new = next((r for r in settings.rows() if r["key"] == row["key"]), row)
    return out | {"row": new, "say": f"바꿨어요. {row['title']}, {show(new, new['value'])}."}
