"""The HUD app's voice assistant (the Bluetooth remote's voice button) asks the S20 about settings over the HUD socket:
"HUDPRM1 {json}" from the HUD, "HUDPRM1R {json}" back to it with the request's id. The answers come from the GC web's
voice commands (s20/web/voice.py), with their rules: a change (driving too, as on the screen) of one setting by its name, a value it can
take, settings that restart openpilot and locked ones on the screen only.

  direct      {text}             a sentence: {handled, ok, error | setting | results | proposal + target}; a change is
                                 only proposed, the HUD applies it with direct_set on the remote's next press
  direct_set  {name, value}      the proposed change, within PROPOSAL_S of its proposal: {ok, before, after, error}
  search      {keywords}         settings by Korean / English words (the assistant's AI): {ok, results}
  get         {name}             one setting: {ok, setting}
  set         {name, value}      a value the driver said (the assistant's AI): {ok, before, after, error}

Anything else the HUD app can ask (cruise buttons, wiper, git pull / reboot) is not done here: {ok: false, error}.
Only the HUD that acknowledges the telemetry is answered."""
import json
import time

from s20.web import voice

PREFIX = b"HUDPRM1 "
REPLY = b"HUDPRM1R "
PROPOSAL_S = 30.0
LIST_S = 60.0
MAX_RESULTS = 9
HELP = "이렇게 말해 보세요. 차선변경 시작 찾아줘. 차선변경 시작 넛지로 바꿔줘. 밝기 올려줘. 오파가 다시 시작되는 설정은 화면에서 바꾸세요."


def setting_info(row: dict) -> dict:
  info = {"name": row["key"], "title": row["title"], "value": row["value"], "shown": voice.show(row, row["value"]),
          "default": row.get("default"), "descr": (row.get("desc") or "")[:200]}
  if row["kind"] == "stepper":
    info.update(min=row["min"], max=row["max"], step=row.get("step") or 1, unit=row.get("unit", "").strip())
  elif row["kind"] == "choice":
    info.update(min=row["min"], max=row["max"], choices=[[v, label] for v, label in row["choices"]])
  else:
    info.update(min=0, max=1, choices=[[0, "꺼짐"], [1, "켜짐"]])
  return info


class HudVoice:
  def __init__(self, settings=None, clock=time.monotonic):
    self._settings = settings
    self.clock = clock
    self.last: list[str] = []
    self.last_at = 0.0
    self.proposal: tuple[str, int, float] | None = None

  @property
  def settings(self):
    if self._settings is None:  # the first question: the settings and the car's state (a thread of its own)
      from s20.web import gcweb
      self._settings = gcweb.Settings(gcweb.State())
    return self._settings

  def answer(self, data: bytes, from_hud: bool) -> bytes | None:
    """the reply datagram to a HUDPRM1 request, None for anything else"""
    if not data.startswith(PREFIX) or not from_hud:
      return None
    try:
      request = json.loads(data[len(PREFIX):].decode("utf-8"))
    except (ValueError, UnicodeError):
      return None
    if not isinstance(request, dict):
      return None
    try:
      reply = self.reply(request)
    except Exception as e:  # the HUD waits for an answer
      reply = {"ok": False, "error": f"S20 오류: {e}"}
    reply["id"] = str(request.get("id", ""))[:40]
    return REPLY + json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

  def reply(self, request: dict) -> dict:
    op = request.get("op")
    if op == "direct":
      return self.direct(request.get("text"))
    if op == "direct_set":
      key, value = request.get("name"), request.get("value")
      p, self.proposal = self.proposal, None
      if p is None or p[0] != key or p[1] != value or self.clock() - p[2] > PROPOSAL_S:
        return {"ok": False, "error": "바꿀 내용을 다시 말해 주세요."}
      return self.change(key, value)
    if op == "set":
      return self.change(request.get("name"), request.get("value"))
    if op == "get":
      row = self.find(request.get("name"))
      return {"ok": True, "setting": setting_info(row)} if row else {"ok": False, "error": "그런 설정이 없어요."}
    if op == "search":
      words = request.get("keywords")
      words = [voice.norm(w) for w in words if isinstance(w, str) and voice.norm(w)] if isinstance(words, list) else []
      rows = self.settings.rows()
      found = []
      for w in words[:8]:
        found += [r for r in voice.search(w, rows) + [r for r in rows if w in voice.norm(r["key"])] if r not in found]
      return {"ok": True, "results": [setting_info(r) for r in found[:MAX_RESULTS]]}
    return {"ok": False, "error": "GC 파일럿에서는 음성으로 할 수 없는 기능이에요."}

  def find(self, name) -> dict | None:
    if not isinstance(name, str) or not name.strip():
      return None
    rows = self.settings.rows()
    return (next((r for r in rows if r["key"] == name), None) or
            next((r for r in rows if voice.norm(name) in voice.names(r)), None))

  def change(self, key, value) -> dict:
    if isinstance(value, bool) or not isinstance(value, int):
      return {"ok": False, "error": "값은 정수로 주세요."}
    ok, before, after, why = voice.apply(self.settings, key, value)
    if not ok:
      return {"ok": False, "error": why}
    return {"ok": True, "before": before["value"], "after": after["value"], "title": after["title"],
            "shown": voice.show(after, after["value"])}

  def direct(self, text) -> dict:
    """one of the recognizer's hypotheses: handled False lets the HUD try the next one, then its AI"""
    if not isinstance(text, str) or not text.strip():
      return {"handled": False, "ok": False, "error": "못 알아들었어요."}
    last = self.last if self.clock() - self.last_at < LIST_S else []
    out = voice.handle(self.settings, [text[:200]], last, change=False)
    kind = out["kind"]
    if kind in ("unknown", "page", "camera"):  # not a setting (menus and the camera are the GC web's)
      return {"handled": False, "ok": False, "error": out["say"]}
    if out.get("list"):
      self.last, self.last_at = out["list"], self.clock()
    if kind == "help":
      return {"handled": True, "ok": False, "error": HELP}
    if kind == "find":
      if not out["titled"]:  # only a description says it ("타이어 공기압"): a question for the assistant's AI
        return {"handled": False, "ok": False, "error": "그런 설정을 찾지 못했어요."}
      found = out["rows"]
      if len(found) == 1:
        r = found[0]
        return {"handled": True, "ok": True, "explain": False,
                "setting": {"title": r["title"], "value": out["say"].split(", ", 1)[-1], "descr": r.get("desc", "")}}
      return {"handled": True, "ok": True,
              "results": [{"title": f"{i + 1}번 {r['title']}", "value": voice.show(r, r["value"])} for i, r in enumerate(found)]}
    p = out.get("proposal")
    if p is None:
      return {"handled": True, "ok": False, "error": out["say"]}
    self.proposal = (p["key"], p["value"], self.clock())
    title = p["title"] if p["kind"] == "stepper" else f"{p['title']}({p['shown']})"
    return {"handled": True, "ok": True, "proposal": {"name": p["key"], "title": title}, "target": p["value"]}
