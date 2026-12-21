from cereal import log
from opendbc.car import structs

EventName = log.OnroadEvent.EventName


def add_mads_events(events, CS: structs.CarState, CS_prev, enabled: bool):
  lat_main = CS.exState.latMain
  lat_main_prev = CS_prev.exState.latMain
  cruise_on = CS.cruiseState.enabled and not CS_prev.cruiseState.enabled
  cruise_off = not CS.cruiseState.enabled and CS_prev.cruiseState.enabled

  # 활성은 차종이 막을 수 있음(blockPcmEnable, 예: 현대 CAN은 최근 버튼 조작이 있어야 함)
  if lat_main and not lat_main_prev and not CS.blockPcmEnable:
    events.add(EventName.pcmEnable)
  elif not lat_main:
    events.add(EventName.pcmDisable)
  elif cruise_on and not enabled and not CS.blockPcmEnable:
    # 조향이 해제된 상태(핸들 개입 등)에서 크루즈를 켜면 조향도 다시 활성.
    # 메인 버튼이 없는 차종(테슬라)은 이 경로로만 다시 켤 수 있다
    events.add(EventName.pcmEnable)
  elif cruise_on:
    events.add(EventName.cruiseOn)
  elif cruise_off:
    events.add(EventName.cruiseOff)
