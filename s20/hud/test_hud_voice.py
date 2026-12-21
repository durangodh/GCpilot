import json

from s20.hud.hud_voice import HudVoice
from s20.web import catalog, gcweb
from s20.web.test_gcweb import FakeState
from s20.web.test_voice import Params


class Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t


class TestHudVoice:
  def setup_method(self):
    self.params = Params()
    self.state = FakeState(known=True, engaged=False, started=True, moving=False)
    self.clock = Clock()
    self.hv = HudVoice(gcweb.Settings(self.state, self.params, rows_fn=catalog.screen_rows), clock=self.clock)

  def ask(self, from_hud=True, **request):
    raw = self.hv.answer(b"HUDPRM1 " + json.dumps(dict(request, id="ab12")).encode(), from_hud)
    if raw is None:
      return None
    assert raw.startswith(b"HUDPRM1R ")
    out = json.loads(raw[len(b"HUDPRM1R "):])
    assert out.pop("id") == "ab12"
    return out

  def test_direct_change_is_proposed_then_applied_on_the_next_press(self):
    out = self.ask(op="direct", text="신호감지 정지만으로 바꿔줘")
    assert out == {"handled": True, "ok": True, "proposal": {"name": "TrafficLightDetectMode", "title": "신호감지(정지만)"},
                   "target": 1}
    assert "TrafficLightDetectMode" not in self.params.d
    out = self.ask(op="direct_set", name="TrafficLightDetectMode", value=1)
    assert (out["ok"], out["before"], out["after"]) == (True, 2, 1)
    assert self.params.d["TrafficLightDetectMode"] == 1
    assert self.ask(op="direct_set", name="TrafficLightDetectMode", value=1)["ok"] is False  # once

  def test_direct_set_needs_its_proposal(self):
    assert self.ask(op="direct_set", name="EonClusterHudBrightness", value=10)["ok"] is False
    self.ask(op="direct", text="밝기 30으로")
    self.clock.t += 31
    assert self.ask(op="direct_set", name="EonClusterHudBrightness", value=30)["ok"] is False
    self.ask(op="direct", text="밝기 30으로")
    assert self.ask(op="direct_set", name="EonClusterHudBrightness", value=40)["ok"] is False  # not what was said
    assert self.params.d == {}

  def test_direct_find_list_and_number(self):
    out = self.ask(op="direct", text="신호감지 알려줘")
    assert out["setting"]["title"] == "신호감지" and "정지·출발" in out["setting"]["value"]
    out = self.ask(op="direct", text="차선변경 찾아줘")
    assert out["results"][1]["title"] == "2번 차선변경 대기"
    out = self.ask(op="direct", text="첫 번째 거 넛지로")
    assert out["proposal"]["name"] == "LaneChangeNeedTorque"

  def test_not_a_setting_goes_on_to_the_next_hypothesis(self):
    assert self.ask(op="direct", text="오늘 날씨 어때")["handled"] is False
    assert self.ask(op="direct", text="로그 열어줘")["handled"] is False
    assert self.ask(op="direct", text="타이어 공기압 알려줘")["handled"] is False  # only a description says it
    assert self.ask(op="direct", text="도움말")["handled"] is True

  def test_while_driving(self):
    self.state.snap.update(moving=True, engaged=True)
    assert self.ask(op="direct", text="밝기 30으로")["proposal"]["name"] == "EonClusterHudBrightness"
    assert self.ask(op="direct_set", name="EonClusterHudBrightness", value=30)["after"] == 30
    assert self.ask(op="set", name="EonClusterHudBrightness", value=40)["after"] == 40
    assert "화면에서만" in self.ask(op="set", name="IsMetric", value=0)["error"]

  def test_ai_tools(self):
    out = self.ask(op="search", keywords=["traffic light", "신호감지"])
    assert out["results"][0]["name"] == "TrafficLightDetectMode"
    assert out["results"][0]["choices"] == [[0, "끔"], [1, "정지만"], [2, "정지·출발"]]
    assert self.ask(op="get", name="신호감지")["setting"]["name"] == "TrafficLightDetectMode"
    assert self.ask(op="get", name="없는 설정")["ok"] is False
    out = self.ask(op="set", name="EonClusterHudBrightness", value=70)
    assert (out["ok"], out["after"]) == (True, 70)
    assert self.ask(op="set", name="EonClusterHudBrightness", value=500)["ok"] is False
    assert self.ask(op="set", name="IsMetric", value=0)["ok"] is False  # restarts openpilot
    assert self.ask(op="washer")["ok"] is False

  def test_only_the_hud(self):
    assert self.ask(from_hud=False, op="get", name="EonClusterHudBrightness") is None
    assert self.hv.answer(b"HUD1", True) is None
    assert self.hv.answer(b"HUDPRM1 {bad", True) is None
