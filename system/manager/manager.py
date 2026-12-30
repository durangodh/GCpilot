#!/usr/bin/env python3
import datetime
import glob
import os
import shutil
import signal
import sys
import time
import traceback

from cereal import car, log
import cereal.messaging as messaging
import openpilot.system.sentry as sentry
from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.text_window import TextWindow
from openpilot.system.hardware import HARDWARE, NPILOT
from openpilot.system.loggerd.boot_cleanup import clear_recording_locks
from openpilot.system.manager.helpers import unblock_stdout, write_onroad_params, save_bootlog
from openpilot.system.manager.process import ensure_running
from openpilot.system.manager.process_config import managed_processes
from openpilot.system.athena.registration import register, UNREGISTERED_DONGLE_ID
from openpilot.common.swaglog import cloudlog, add_file_handler
from openpilot.system.version import get_build_metadata, terms_version, training_version
from openpilot.system.hardware.hw import Paths


def manager_init() -> None:
  save_bootlog()

  build_metadata = get_build_metadata()

  params = Params()
  params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
  params.clear_all(ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION)
  params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
  params.clear_all(ParamKeyFlag.CLEAR_ON_IGNITION_ON)
  if build_metadata.release_channel:
    params.clear_all(ParamKeyFlag.DEVELOPMENT_ONLY)

  if params.get_bool("RecordFrontLock"):
    params.put_bool("RecordFront", True)

  # set unset params to their default value
  for k in params.all_keys():
    default_value = params.get_default_value(k)
    if default_value is not None and params.get(k) is None:
      params.put(k, default_value)

  # GC pilot: local time (Timezone, Asia/Seoul) for every process, as g_blinker's timezoned; the chroot is UTC
  if NPILOT:
    from s20.timezoned import apply_env
    apply_env(params)
    # the downloadable K-models were removed: their files (about 130 MB) go too
    for folder in glob.glob('/data/models/kmodel_*'):
      shutil.rmtree(folder, ignore_errors=True)
    from s20.navi.params_extra import migrate_autospeed_on, migrate_camera_defaults, migrate_camera_ref, migrate_curve_mode, \
      migrate_curve_ref, migrate_curve_rom, migrate_road_adjust_ref, \
      migrate_long_ref_defaults, migrate_cruise_max_ref, migrate_cruise_max_rom, migrate_t_follow_rom, migrate_atc_on_off
    # cameras slowed for earlier and softer: the old defaults (0.80 m/s^2, 7 s) move to 0.40 / 5 s, once
    migrate_camera_defaults()
    # then cameras and bumps as the reference (1.20 m/s^2, 6 s): the earlier defaults move, once
    migrate_camera_ref()
    # ATC as a switch with its mode (steering / steering and speed), the old choice kept, once
    migrate_atc_on_off()
    # the curve slowdown choice moved to nTune with four choices, the old choice kept, once
    migrate_curve_mode()
    # then the vision curve speed's factor as the reference now: the earlier default 120 % moves to 100 %, once
    migrate_curve_ref()
    # then the curve slowdown choice as the phone ROM, three choices (basic, map near a maneuver, map), once
    migrate_curve_rom()
    # the set speed kept when the road limit goes down, as the reference: the earlier default 50 moves to 0, once
    migrate_road_adjust_ref()
    # Autospeed on by default as the phone ROM's: on once for devices that had the earlier default (off) written
    migrate_autospeed_on()
    # following times 1.1 / 1.2 / 1.4 / 1.6 s and the eco cruise as the reference's: the earlier defaults move, once
    migrate_long_ref_defaults()
    # then the following times set the phone ROM's planner with its defaults (1.0 / 1.2 / 1.5 / 1.8 s), once
    migrate_t_follow_rom()
    # the top accel by speed back in nTune with the reference's values (old files of these keys may remain), once
    migrate_cruise_max_ref()
    # then the top accel by speed sets the accel limit at the phone ROM's speeds with its values, once
    migrate_cruise_max_rom()

  # Create folders needed for msgq
  try:
    os.mkdir(Paths.shm_path())
  except FileExistsError:
    pass
  except PermissionError:
    print(f"WARNING: failed to make {Paths.shm_path()}")

  # recordings a power cut left marked as being written: the deleter would keep them for good
  clear_recording_locks()

  # set params
  serial = HARDWARE.get_serial()
  params.put("Version", build_metadata.openpilot.version)
  params.put("TermsVersion", terms_version)
  params.put("TrainingVersion", training_version)
  params.put("GitCommit", build_metadata.openpilot.git_commit)
  params.put("GitCommitDate", build_metadata.openpilot.git_commit_date)
  params.put("GitBranch", build_metadata.channel)
  params.put("GitRemote", build_metadata.openpilot.git_origin)
  params.put_bool("IsTestedBranch", build_metadata.tested_channel)
  params.put_bool("IsReleaseBranch", build_metadata.release_channel)
  params.put("HardwareSerial", serial)

  # set dongle id
  reg_res = register(show_spinner=True)
  if reg_res:
    dongle_id = reg_res
  else:
    raise Exception(f"Registration failed for device {serial}")
  os.environ['DONGLE_ID'] = dongle_id  # Needed for swaglog
  os.environ['GIT_ORIGIN'] = build_metadata.openpilot.git_normalized_origin # Needed for swaglog
  os.environ['GIT_BRANCH'] = build_metadata.channel # Needed for swaglog
  os.environ['GIT_COMMIT'] = build_metadata.openpilot.git_commit # Needed for swaglog

  if not build_metadata.openpilot.is_dirty:
    os.environ['CLEAN'] = '1'

  # init logging
  sentry.init(sentry.SentryProject.SELFDRIVE)
  cloudlog.bind_global(dongle_id=dongle_id,
                       version=build_metadata.openpilot.version,
                       origin=build_metadata.openpilot.git_normalized_origin,
                       branch=build_metadata.channel,
                       commit=build_metadata.openpilot.git_commit,
                       dirty=build_metadata.openpilot.is_dirty,
                       device=HARDWARE.get_device_type())

  # preimport all processes
  for p in managed_processes.values():
    p.prepare()


def manager_cleanup() -> None:
  # send signals to kill all procs
  for p in managed_processes.values():
    p.stop(block=False)

  # ensure all are killed
  for p in managed_processes.values():
    p.stop(block=True)

  cloudlog.info("everything is dead")


# npilot: 온로드 시험(NpilotOnroadTest) 중 띄우는 운전용 프로세스
# GC pilot: soundd too, so the screen recording's spoken start / stop is heard in the test (no selfdrived there, so
# it has no alert to play)
NPILOT_ONROAD_TEST_PROCS = {"npilot_camerad", "modeld", "calibrationd", "soundd"}


def manager_thread() -> None:
  cloudlog.bind(daemon="manager")
  cloudlog.info("manager start")
  cloudlog.info({"environ": os.environ})

  params = Params()

  ignore: list[str] = []
  if params.get("DongleId") in (None, UNREGISTERED_DONGLE_ID):
    ignore += ["manage_athenad", "uploader"]
  if os.getenv("NOBOARD") is not None:
    ignore.append("pandad")
  ignore += [x for x in os.getenv("BLOCK", "").split(",") if len(x) > 0]

  # npilot: 이전 온로드 시험이 남긴 mock 차량 기록 제거(다음 주행에서 학습값이 지워지지 않게)
  try:
    persistent_cp = params.get("CarParamsPersistent")
    if persistent_cp is not None:
      with car.CarParams.from_bytes(persistent_cp) as cp:
        if cp.brand == "mock":
          params.remove("CarParamsPersistent")
  except Exception:
    cloudlog.exception("failed to check CarParamsPersistent")

  sm = messaging.SubMaster(['deviceState', 'carParams', 'pandaStates'], poll='deviceState')
  pm = messaging.PubMaster(['managerState'])

  write_onroad_params(False, params)
  ensure_running(managed_processes.values(), False, params=params, CP=sm['carParams'], not_run=ignore)

  started_prev = False
  ignition_prev = False
  onroad_test = False

  while True:
    sm.update(1000)

    started = sm['deviceState'].started

    if started and not started_prev:
      params.clear_all(ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION)
      onroad_test = params.get_bool("NpilotOnroadTest")
    elif not started and started_prev:
      params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    if not started:
      onroad_test = False

    ignition = any(ps.ignitionLine or ps.ignitionCan for ps in sm['pandaStates'] if ps.pandaType != log.PandaState.PandaType.unknown)
    if ignition and not ignition_prev:
      params.clear_all(ParamKeyFlag.CLEAR_ON_IGNITION_ON)
    # npilot: 실제 점화면 시험 아님
    if ignition:
      onroad_test = False

    # update onroad params, which drives pandad's safety setter thread
    if started != started_prev:
      write_onroad_params(started, params)

    started_prev = started
    ignition_prev = ignition

    not_run = ignore
    if onroad_test:
      not_run = ignore + [name for name, p in managed_processes.items()
                          if name not in NPILOT_ONROAD_TEST_PROCS and not p.should_run(False, params, sm['carParams'])]
    ensure_running(managed_processes.values(), started, params=params, CP=sm['carParams'], not_run=not_run)

    running = ' '.join("{}{}\u001b[0m".format("\u001b[32m" if p.proc.is_alive() else "\u001b[31m", p.name)
                       for p in managed_processes.values() if p.proc)
    print(running)
    cloudlog.debug(running)

    # send managerState
    msg = messaging.new_message('managerState', valid=True)
    msg.managerState.processes = [p.get_process_state_msg() for p in managed_processes.values()]
    pm.send('managerState', msg)

    # kick AGNOS power monitoring watchdog
    try:
      if sm.all_checks(['deviceState']):
        with open("/var/tmp/power_watchdog", "w") as f:
          f.write(str(time.monotonic()))
    except Exception:
      pass

    # Exit main loop when uninstall/shutdown/reboot is needed
    shutdown = False
    for param in ("DoUninstall", "DoShutdown", "DoReboot"):
      if params.get_bool(param):
        shutdown = True
        params.put("LastManagerExitReason", f"{param} {datetime.datetime.now()}")
        cloudlog.warning(f"Shutting down manager - {param} set")

    if shutdown:
      break


def main() -> None:
  manager_init()
  if os.getenv("PREPAREONLY") is not None:
    return

  # SystemExit on sigterm
  signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(1))

  try:
    manager_thread()
  except Exception:
    traceback.print_exc()
    sentry.capture_exception()
  finally:
    manager_cleanup()

  params = Params()
  if params.get_bool("DoUninstall"):
    cloudlog.warning("uninstalling")
    HARDWARE.uninstall()
  elif params.get_bool("DoReboot"):
    cloudlog.warning("reboot")
    HARDWARE.reboot()
  elif params.get_bool("DoShutdown"):
    cloudlog.warning("shutdown")
    HARDWARE.shutdown()


if __name__ == "__main__":
  unblock_stdout()

  try:
    main()
  except KeyboardInterrupt:
    print("got CTRL-C, exiting")
  except Exception:
    add_file_handler(cloudlog)
    cloudlog.exception("Manager failed to start")

    try:
      managed_processes['ui'].stop()
    except Exception:
      pass

    # Show last 3 lines of traceback
    error = traceback.format_exc(-3)
    error = "Manager failed to start\n\n" + error
    with TextWindow(error) as t:
      t.wait_for_exit()

    raise

  # manual exit because we are forked
  sys.exit(0)
