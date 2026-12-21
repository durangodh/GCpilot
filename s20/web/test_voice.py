from s20.web import catalog, gcweb, voice
from s20.web.test_gcweb import FakeParams, FakeState


class Params(FakeParams):
  DEFAULTS = {**FakeParams.DEFAULTS, "TrafficLightDetectMode": "2", "EonClusterHudBrightness": "50",
              "LaneChangeNeedTorque": "0", "NpilotLogging": "0"}


class TestVoice:
  def setup_method(self):
    self.params = Params()
    self.state = FakeState(known=True, engaged=False, started=False, moving=False)
    self.settings = gcweb.Settings(self.state, self.params, rows_fn=catalog.screen_rows)
    self.last = []

  def say(self, *texts):
    out = voice.handle(self.settings, list(texts), self.last)
    self.last = out.get("list", self.last)
    return out

  def test_find_reads_the_value(self):
    out = self.say("신호감지 찾아줘")
    assert (out["page"], out["keys"]) == ("settings", ["TrafficLightDetectMode"])
    assert "지금 정지·출발" in out["say"]
    assert "TrafficLightDetectMode" not in self.params.d

  def test_change_by_name(self):
    out = self.say("신호감지를 정지만으로 바꿔 줘.")
    assert self.params.d["TrafficLightDetectMode"] == 1
    assert out["row"]["value"] == 1
    assert "바꿨어요" in out["say"]
    self.say("밝기 육십으로 해줘")
    assert self.params.d["EonClusterHudBrightness"] == 60
    self.say("밝기 올려줘")
    assert self.params.d["EonClusterHudBrightness"] == 65  # one step
    self.say("수평선 보정 마이너스 5로")
    assert self.params.d["EonClusterHudViewPitch"] == -5
    self.say("주간 밝기 40으로 바꿔")  # the longer name, not 밝기
    assert self.params.d["EonClusterHudDayBrightness"] == 40
    assert self.params.d["EonClusterHudBrightness"] == 65

  def test_numbered_list(self):
    out = self.say("차선변경 찾아줘")
    assert len(out["keys"]) > 3
    assert "2번 차선변경 대기" in out["say"]
    self.say("첫 번째 거 넛지로 바꿔줘")
    assert self.params.d["LaneChangeNeedTorque"] == 1
    assert self.say("깜박이 찾아줘")["keys"][:2] == ["DhBcanBlinker", "DhBcanBlinkerHold"]  # names, then descriptions
    assert "몇 번째" in self.say("그거 켜줘")["say"]
    assert "DhBcanBlinker" not in self.params.d

  def test_no_change_without_a_clear_value(self):
    assert "정수" in self.say("회전 속도 3.5로")["say"]
    assert "사이로" in self.say("회전 속도 150으로")["say"]
    assert "고를 수 있는 값" in self.say("신호감지 빠르게로 바꿔줘")["say"]
    assert "다르게" in self.say("크루즈 켜짐 거리 300으로", "크루즈 켜짐 거리 400으로")["say"]
    assert self.params.d == {}

  def test_driving_too_but_not_the_restart_settings(self):
    self.state.snap.update(started=True, moving=True, engaged=True)
    assert "바꿨어요" in self.say("밝기 30으로")["say"]  # as on the screen
    assert self.params.d["EonClusterHudBrightness"] == 30
    self.state.snap.update(moving=False, engaged=False)
    assert "화면에서만" in self.say("미터법 사용 꺼줘")["say"]
    assert "IsMetric" not in self.params.d
    self.params.d["NpilotLoggingLock"] = True
    assert "잠긴" in self.say("주행 로그 기록 켜줘")["say"]
    assert "NpilotLogging" not in self.params.d

  def test_menus(self):
    assert self.say("로그 열어줘")["page"] == "records"
    assert self.say("설정 화면 보여줘")["page"] == "settings"
    out = self.say("카메라 켜줘")
    assert (out["page"], out["camera"]) == ("drive", True)
    assert self.say("카메라 꺼")["camera"] is False
    assert "이렇게 말해" in self.say("도움말")["say"]
    assert "page" not in self.say("안녕")
    assert "다시" in self.say()["say"]

  def test_korean_numbers(self):
    assert voice.korean_number("이백사십") == 240
    assert voice.korean_number("십오") == 15
    assert voice.korean_number("영") == 0
    assert voice.korean_number("이삼") is None
    assert voice.korean_number("십백") is None
