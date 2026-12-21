"""
npilot MADS(조향 단독 활성) 차량 계층: 조향 메인(CarState.exState.latMain) 상태를 만든다.

차종은 CarStateBase.lat_main_inputs()에서 두 가지만 넘긴다.
  - main: 차량 메인 신호(bool). 메인 신호가 없어 버튼으로만 켜고 끄면 None
  - toggle: 이번 주기에 조향 메인 토글 버튼이 눌렸는지(상승 에지)
기본 구현은 main = cruiseState.available, toggle = False라서 latMain은 차량 크루즈 메인과 같다.
활성·해제 이벤트는 selfdrive/car/mads.py가 latMain을 보고 만든다.
"""


class MadsMainTracker:
  def __init__(self):
    self.lat_main = False
    self.prev_main: bool | None = None

  def update(self, main: bool | None, toggle: bool) -> bool:
    if main is not None:
      # 메인 신호가 바뀌면 그 값을 따름(켜짐 → 조향 메인 켬, 꺼짐 → 끔), 바뀐 주기의 토글은 무시
      if main != self.prev_main:
        self.lat_main = main
      # 메인이 켜져 있을 때만 버튼으로 켜고 끔
      elif toggle and main:
        self.lat_main = not self.lat_main
      self.prev_main = main
    elif toggle:
      self.lat_main = not self.lat_main
    return self.lat_main
