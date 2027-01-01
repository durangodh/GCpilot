import os
import operator
import platform

from cereal import car
from openpilot.common.params import Params
from openpilot.system.micd import CABIN_NOISE_VOLUME
from openpilot.system.hardware import PC, TICI, NPILOT
from openpilot.system.manager.process import PythonProcess, NativeProcess, DaemonProcess

WEBCAM = os.getenv("USE_WEBCAM") is not None

def driverview(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started or params.get_bool("IsDriverViewEnabled")

def notcar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and CP.notCar

def iscar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not CP.notCar

def npilot_onroad_test(params: Params) -> bool:
  # nPilotOS onroad test from the home screen (no car or panda): never logs or records, whatever the toggles
  return NPILOT and params.get_bool("NpilotOnroadTest")

def logging(started: bool, params: Params, CP: car.CarParams) -> bool:
  run = (not CP.notCar) or not params.get_bool("DisableLogging")
  if NPILOT:
    run = run and (params.get_bool("NpilotLogging") or params.get_bool("NpilotRecordVideo"))
  return started and run and not npilot_onroad_test(params)

def video(started: bool, params: Params, CP: car.CarParams) -> bool:
  # nPilotOS records road + wide video (hardware HEVC, ~300 MB a minute) only on request, never in the onroad test
  return started and (not NPILOT or params.get_bool("NpilotRecordVideo")) and not npilot_onroad_test(params)

def ublox_available() -> bool:
  return os.path.exists('/dev/ttyHS0') and not os.path.exists('/persist/comma/use-quectel-gps')

def ublox(started: bool, params: Params, CP: car.CarParams) -> bool:
  use_ublox = ublox_available()
  if use_ublox != params.get_bool("UbloxAvailable"):
    params.put_bool("UbloxAvailable", use_ublox)
  return started and use_ublox

def joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("JoystickDebugMode")

def not_joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("JoystickDebugMode")

def long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("LongitudinalManeuverMode")

def not_long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("LongitudinalManeuverMode")

def qcomgps(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not ublox_available()

def parallax(params: Params) -> bool:
  return params.get("ParallaxMode", return_default=True) > 0 and bool(params.get("JetlinkAddress"))

def signal_camera(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get("SignalCamera", return_default=True) > 0 and bool(params.get("JetlinkAddress"))

def microphone(started: bool, params: Params, CP: car.CarParams) -> bool:
  # without CABIN_NOISE_VOLUME only audio recording (loggerd, feedbackd) and Parallax (selfdrive/modeld/parallax, nothing kept) need micd
  return iscar(started, params, CP) and (CABIN_NOISE_VOLUME or parallax(params) or params.get_bool("RecordAudio") or params.get_bool("RecordAudioFeedback"))

def always_run(started: bool, params: Params, CP: car.CarParams) -> bool:
  return True

def wired_model(started: bool, params: Params, CP: car.CarParams) -> bool:
  return (params.get("JetlinkAddress") or "").partition(":")[0].strip().lower() == "auto"

def only_onroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started

def only_offroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return not started

def not_engaged(started: bool, params: Params, CP: car.CarParams) -> bool:
  # npilot: 운전 중이라도 인게이지가 아니면 켠다(IsEngaged는 hardwared가 selfdriveState로 기록). 인게이지하면 끈다.
  if params.get_bool("DisableUpdates"):
    return False
  return not started or not params.get_bool("IsEngaged")

def or_(*fns):
  return lambda *args: operator.or_(*(fn(*args) for fn in fns))

def and_(*fns):
  return lambda *args: operator.and_(*(fn(*args) for fn in fns))

procs = [
  DaemonProcess("manage_athenad", "system.athena.manage_athenad", "AthenadPid"),

  # nPilotOS: rlog/qlog (community toggle NpilotLogging) and swaglog; video only with NpilotRecordVideo
  NativeProcess("loggerd", "system/loggerd", ["./loggerd"], logging),
  # its stderr also in ~/.comma/encoderd.log: it aborted once at the start of a drive (2026-10-28, exit -6) with the
  # message lost from the tmux scrollback
  NativeProcess("encoderd", "system/loggerd", ["./encoderd"], video, stderr_log=os.path.expanduser("~/.comma/encoderd.log")),
  NativeProcess("stream_encoderd", "system/loggerd", ["./encoderd", "--stream"], notcar),
  PythonProcess("logmessaged", "system.logmessaged", always_run, enabled=NPILOT),

  NativeProcess("camerad", "system/camerad", ["./camerad"], driverview, enabled=not WEBCAM and not NPILOT),
  PythonProcess("npilot_camerad", "system.npilot.camerad", driverview, enabled=NPILOT),
  PythonProcess("webcamerad", "tools.webcam.camerad", driverview, enabled=WEBCAM),
  #NativeProcess("logcatd", "system/logcatd", ["./logcatd"], only_onroad, platform.system() != "Darwin"),
  NativeProcess("proclogd", "system/proclogd", ["./proclogd"], only_onroad, platform.system() != "Darwin"),
  PythonProcess("micd", "system.micd", microphone),
  PythonProcess("timed", "system.timed", always_run, enabled=not PC),

  PythonProcess("modeld", "selfdrive.modeld.modeld", only_onroad),
  PythonProcess("signal_lightd", "selfdrive.modeld.signal_light.observer", signal_camera),
  PythonProcess("dmonitoringmodeld", "selfdrive.modeld.dmonitoringmodeld", driverview, enabled=(WEBCAM or not PC)),

  PythonProcess("sensord", "system.sensord.sensord", only_onroad, enabled=not PC),
  PythonProcess("npilot_sensord", "system.npilot.sensord", only_onroad, enabled=NPILOT),
  # always: the sidebar GPS metric shows the fix before driving (NPilotGnss keeps GPS on while connected)
  PythonProcess("npilot_gpsd", "system.npilot.gpsd", always_run, enabled=NPILOT),
  NativeProcess("npilot_wired_link", "system/npilot", ["./wired_link"], wired_model, enabled=NPILOT),
  # the UI exits to apply a language change and relies on the watchdog to come back (also on nPilotOS)
  NativeProcess("ui", "selfdrive/ui", ["./ui"], always_run, watchdog_max_dt=(5 if not PC or NPILOT else None)),
  PythonProcess("raylib_ui", "selfdrive.ui.ui", always_run, enabled=False, watchdog_max_dt=(5 if not PC else None)),
  PythonProcess("soundd", "selfdrive.ui.soundd", only_onroad),
  PythonProcess("locationd", "selfdrive.locationd.locationd", only_onroad),
  NativeProcess("_pandad", "selfdrive/pandad", ["./pandad"], always_run, enabled=False),
  PythonProcess("calibrationd", "selfdrive.locationd.calibrationd", only_onroad),
  PythonProcess("torqued", "selfdrive.locationd.torqued", only_onroad),
  PythonProcess("controlsd", "selfdrive.controls.controlsd", and_(not_joystick, iscar)),
  #PythonProcess("joystickd", "tools.joystick.joystickd", or_(joystick, notcar)),
  PythonProcess("selfdrived", "selfdrive.selfdrived.selfdrived", only_onroad),
  PythonProcess("card", "selfdrive.car.card", only_onroad),
  PythonProcess("deleter", "system.loggerd.deleter", always_run),
  PythonProcess("dmonitoringd", "selfdrive.monitoring.dmonitoringd", driverview, enabled=(WEBCAM or not PC)),
  PythonProcess("qcomgpsd", "system.qcomgpsd.qcomgpsd", qcomgps, enabled=TICI),
  PythonProcess("pandad", "selfdrive.pandad.pandad", always_run),
  PythonProcess("paramsd", "selfdrive.locationd.paramsd", only_onroad),
  PythonProcess("lagd", "selfdrive.locationd.lagd", only_onroad),
  NativeProcess("ubloxd", "system/ubloxd", ["./ubloxd"], ublox, enabled=TICI),
  PythonProcess("pigeond", "system.ubloxd.pigeond", ublox, enabled=TICI),
  PythonProcess("plannerd", "selfdrive.controls.plannerd", not_long_maneuver),
  PythonProcess("maneuversd", "tools.longitudinal_maneuvers.maneuversd", long_maneuver),
  PythonProcess("radard", "selfdrive.gc.radar.radard_dpath", only_onroad),
  PythonProcess("hardwared", "system.hardware.hardwared", always_run),
  #PythonProcess("tombstoned", "system.tombstoned", always_run, enabled=not PC),
  # npilot: 운전 중이라도 인게이지가 아니면 소프트웨어 화면에서 업데이트를 확인·다운로드·설치할 수 있게 한다(운전 중에는 새 자동 확인을 시작하지 않음, updated.py)
  PythonProcess("updated", "system.updated.updated", not_engaged, enabled=not PC or NPILOT),
  #PythonProcess("uploader", "system.loggerd.uploader", always_run),
  #PythonProcess("statsd", "system.statsd", always_run),
  #PythonProcess("feedbackd", "selfdrive.ui.feedback.feedbackd", only_onroad),

  # debug procs
  #NativeProcess("bridge", "cereal/messaging", ["./bridge"], notcar),
  #PythonProcess("webrtcd", "system.webrtc.webrtcd", notcar),
  #PythonProcess("webjoystick", "tools.bodyteleop.web", notcar),
  #PythonProcess("joystick", "tools.joystick.joystick_control", and_(joystick, iscar)),

  # the phone ROM's old nav app link (UDP 3843: naviData / naviObstacles, ngpsd / nobsd) is off: the nav apps go to
  # s20navid, whose camera / section slowdown is the planner's (s20/navi/planner_hook.py)
  #PythonProcess("navi_controller", "selfdrive.controls.neokii.navi_controller", always_run),
  #PythonProcess("navi_route", "selfdrive.controls.neokii.navi_route", only_onroad, enabled=Params().get_bool('UseExternalNaviRoutes')),

  # GC pilot: the nav apps' guidance / map pictures (UDP 7705 discovery, WebSocket 7714) and the HUD phone link
  # (UDP 7210 telemetry, TCP 7211 pictures, idle until S20Hud is on)
  PythonProcess("s20navid", "s20.navi.navid", always_run),
  PythonProcess("s20hud", "s20.hud.remote_hud", always_run),
  # the phone ROM's panel stays dim at any Android brightness: set the backlight itself (s20/brightnessd.py)
  PythonProcess("s20brightnessd", "s20.brightnessd", always_run),
  # SSH on port 8022 while SshEnabled is on (settings -> network), as an EON (s20/sshd.py)
  PythonProcess("s20sshd", "s20.sshd", always_run),
  # two vibrations when the phone starts to reboot or power off: starts the Android side's watcher (s20/buzzd.py)
  PythonProcess("s20buzzd", "s20.buzzd", always_run),
  # Android's time zone from the Timezone param (Asia/Seoul), as g_blinker's timezoned (s20/timezoned.py)
  PythonProcess("s20timezoned", "s20.timezoned", always_run, enabled=NPILOT),
  # g_blinker's Genesis DH B-CAN ESP32 blinker (DhBcanBlinker), idle while off (s20/glb/bcan_blinker.py)
  PythonProcess("s20bcanblinker", "s20.glb.bcan_blinker", always_run),
  # g_blinker's Bluetooth remote: lane change / NOO buttons, idle while off (s20/glb/bt_remote.py)
  PythonProcess("s20btremote", "s20.glb.bt_remote", always_run),
  # the tyre pressures (TPMS11) for the HUD app, as g_blinker's carstate read them (s20/sensord/s20tpmsd.py)
  PythonProcess("s20tpmsd", "s20.sensord.s20tpmsd", only_onroad),
  # GC web on port 7000: settings, update, logs and the road camera from another phone or PC (s20/web/gcweb.py)
  PythonProcess("s20gcweb", "s20.web.gcweb", always_run, enabled=NPILOT),
]

# Settings -> Mount angle (fitting a new mount, selfdrive/ui/qt/offroad/mount_view.cc): the road camera and the
# accelerometer also offroad while it is open, so it works without the panda
def _or_mount_view(should_run):
  return lambda started, params, CP: should_run(started, params, CP) or params.get_bool("S20MountView")

for _p in procs:
  if _p.name.endswith(("camerad", "sensord")):
    _p.should_run = _or_mount_view(_p.should_run)

managed_processes = {p.name: p for p in procs}
