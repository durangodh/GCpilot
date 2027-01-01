#pragma once

#include <string>
#include <unordered_map>

#include "cereal/gen/cpp/log.capnp.h"

inline static std::unordered_map<std::string, ParamKeyAttributes> keys = {
    {"AccessToken", {CLEAR_ON_MANAGER_START | DONT_LOG, STRING}},
    {"AdbEnabled", {PERSISTENT, BOOL}},
    {"AlwaysOnDM", {PERSISTENT, BOOL}},
    {"ApiCache_Device", {PERSISTENT, STRING}},
    {"ApiCache_FirehoseStats", {PERSISTENT, JSON}},
    {"AssistNowToken", {PERSISTENT, STRING}},
    {"AthenadPid", {PERSISTENT, INT}},
    {"AthenadUploadQueue", {PERSISTENT, JSON}},
    {"AthenadRecentlyViewedRoutes", {PERSISTENT, STRING}},
    {"BootCount", {PERSISTENT, INT}},
    {"CalibrationParams", {PERSISTENT, BYTES}},
    {"CameraDebugExpGain", {CLEAR_ON_MANAGER_START, STRING}},
    {"CameraDebugExpTime", {CLEAR_ON_MANAGER_START, STRING}},
    {"CarBatteryCapacity", {PERSISTENT, INT}},
    {"CarParams", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BYTES}},
    {"CarParamsCache", {CLEAR_ON_MANAGER_START, BYTES}},
    {"CarParamsPersistent", {PERSISTENT, BYTES}},
    {"CarParamsPrevRoute", {PERSISTENT, BYTES}},
    {"CompletedTrainingVersion", {PERSISTENT, STRING, "0"}},
    {"ControlsReady", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"CurrentBootlog", {PERSISTENT, STRING}},
    {"CurrentRoute", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, STRING}},
    {"DisableLogging", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"DisablePowerDown", {PERSISTENT, BOOL}},
    {"DisableUpdates", {PERSISTENT, BOOL}},
    {"DisengageOnAccelerator", {PERSISTENT, BOOL, "0"}},
    {"DongleId", {PERSISTENT, STRING}},
    {"DoReboot", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DoShutdown", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DoUninstall", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DriverLockoutCount", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, INT}},
    {"Offroad_DriverMonitoringUncertain", {CLEAR_ON_MANAGER_START, JSON}},
    {"DriverTooDistracted", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, BOOL}},
    {"AlphaLongitudinalEnabled", {PERSISTENT | DEVELOPMENT_ONLY, BOOL}},
    {"FirmwareQueryDone", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"ForcePowerDown", {PERSISTENT, BOOL}},
    {"GitBranch", {PERSISTENT, STRING}},
    {"GitCommit", {PERSISTENT, STRING}},
    {"GitCommitDate", {PERSISTENT, STRING}},
    {"GitDiff", {PERSISTENT, STRING}},
    {"GithubSshKeys", {PERSISTENT, STRING}},
    {"GithubUsername", {PERSISTENT, STRING}},
    {"GitRemote", {PERSISTENT, STRING}},
    {"GsmApn", {PERSISTENT, STRING}},
    {"GsmMetered", {PERSISTENT, BOOL, "1"}},
    {"GsmRoaming", {PERSISTENT, BOOL}},
    {"HardwareSerial", {PERSISTENT, STRING}},
    {"HasAcceptedTerms", {PERSISTENT, STRING, "0"}},
    {"InstallDate", {PERSISTENT, TIME}},
    {"IsDriverViewEnabled", {CLEAR_ON_MANAGER_START, BOOL}},
    {"S20MountView", {CLEAR_ON_MANAGER_START, BOOL}},  // settings -> Mount angle is open (process_config.py)
    {"IsEngaged", {PERSISTENT, BOOL}},
    {"IsLdwEnabled", {PERSISTENT, BOOL}},
    {"IsMetric", {PERSISTENT, BOOL, "1"}},
    {"IsOffroad", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsOnroad", {PERSISTENT, BOOL}},
    {"IsRhdDetected", {PERSISTENT, BOOL}},
    {"IsReleaseBranch", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsTakingSnapshot", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsTestedBranch", {CLEAR_ON_MANAGER_START, BOOL}},
    {"JoystickDebugMode", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"LanguageSetting", {PERSISTENT, STRING, "main_ko"}},
    {"LastAthenaPingTime", {CLEAR_ON_MANAGER_START, INT}},
    {"LastGPSPosition", {PERSISTENT, STRING}},
    {"LastManagerExitReason", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastOffroadStatusPacket", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, JSON}},
    {"LastPowerDropDetected", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastUpdateException", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastUpdateRouteCount", {PERSISTENT, INT, "0"}},
    {"LastUpdateTime", {PERSISTENT, TIME}},
    {"LastUpdateUptimeOnroad", {PERSISTENT, FLOAT, "0.0"}},
    {"LiveDelay", {PERSISTENT, BYTES}},
    {"LiveParameters", {PERSISTENT, JSON}},
    {"LiveParametersV2", {PERSISTENT, BYTES}},
    {"LiveTorqueParameters", {PERSISTENT | DONT_LOG, BYTES}},
    {"LocationFilterInitialState", {PERSISTENT, BYTES}},
    {"LongitudinalManeuverMode", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"LongitudinalPersonality", {PERSISTENT, INT, std::to_string(static_cast<int>(cereal::LongitudinalPersonality::STANDARD))}},
    {"SccGapAdjust", {PERSISTENT, INT, "4"}},  // the following gap 1..4, the wheel's distance button (as the phone ROM)
    {"NetworkMetered", {PERSISTENT, BOOL}},
    {"ObdMultiplexingChanged", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"ObdMultiplexingEnabled", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"Offroad_CarUnrecognized", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_ConnectivityNeeded", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ConnectivityNeededPrompt", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ExcessiveActuation", {PERSISTENT, JSON}},
    {"Offroad_IsTakingSnapshot", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_NeosUpdate", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_NoFirmware", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_NpilotCameraRom", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_NpilotRecordDropped", {PERSISTENT, JSON}},
    {"Offroad_Recalibration", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_StorageMissing", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_TemperatureTooHigh", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_UnregisteredHardware", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_UpdateFailed", {CLEAR_ON_MANAGER_START, JSON}},
    {"OnroadCycleRequested", {CLEAR_ON_MANAGER_START, BOOL}},
    {"NpilotOnroadTest", {CLEAR_ON_MANAGER_START, BOOL}},
    {"OpenpilotEnabledToggle", {PERSISTENT, BOOL, "1"}},
    {"PandaHeartbeatLost", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"PandaSomResetTriggered", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"PandaSignatures", {CLEAR_ON_MANAGER_START, BYTES}},
    {"PrimeType", {PERSISTENT, INT}},
    {"RecordAudio", {PERSISTENT, BOOL}},
    {"RecordAudioFeedback", {PERSISTENT, BOOL, "0"}},
    {"RecordFront", {PERSISTENT, BOOL}},
    {"RecordFrontLock", {PERSISTENT, BOOL}},  // for the internal fleet
    {"SecOCKey", {PERSISTENT | DONT_LOG, STRING}},
    {"RouteCount", {PERSISTENT, INT, "0"}},
    {"SnoozeUpdate", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"SshEnabled", {PERSISTENT, BOOL}},
    {"TermsVersion", {PERSISTENT, STRING}},
    {"TrainingVersion", {PERSISTENT, STRING}},
    {"UbloxAvailable", {PERSISTENT, BOOL}},
    {"UpdateAvailable", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"UpdateFailedCount", {CLEAR_ON_MANAGER_START, INT}},
    {"UpdaterAvailableBranches", {PERSISTENT, STRING}},
    {"UpdaterCurrentDescription", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterCurrentReleaseNotes", {CLEAR_ON_MANAGER_START, BYTES}},
    {"UpdaterFetchAvailable", {CLEAR_ON_MANAGER_START, BOOL}},
    {"UpdaterNewDescription", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterNewReleaseNotes", {CLEAR_ON_MANAGER_START, BYTES}},
    {"UpdaterState", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterTargetBranch", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterLastFetchTime", {PERSISTENT, TIME}},
    {"UptimeOffroad", {PERSISTENT, FLOAT, "0.0"}},
    {"UptimeOnroad", {PERSISTENT, FLOAT, "0.0"}},
    {"Version", {PERSISTENT, STRING}},

    // Community
    {"SupportedCars", {PERSISTENT, STRING}},
    {"SelectedCar_v2", {PERSISTENT, STRING}},
    {"SccOnBus2", {PERSISTENT, BOOL}},
    {"CruiseStateControl", {PERSISTENT, BOOL}},
    {"IsLdwsCar", {PERSISTENT, BOOL}},
    {"HapticFeedbackWhenSpeedCamera", {PERSISTENT, BOOL}},
    {"UseExternalNaviRoutes", {PERSISTENT, BOOL, "1"}},
    {"DriverCameraOnReverse", {PERSISTENT, BOOL, "1"}},
    {"CanFdHda2", {PERSISTENT, BOOL}},
    {"SyncSetSpeedWhileGas", {PERSISTENT, BOOL, "1"}},
    {"ExperimentalMode", {PERSISTENT, BOOL, "1"}},  // shown as Autospeed, on by default as the phone ROM's (selfdrived)
    {"CurveSpeedSource", {PERSISTENT, INT, "0"}},  // the old curve choice (0 model, 1 map, 2 both), read once by migrate_curve_mode()
    {"CurveSpeedMode", {PERSISTENT, INT, "0"}},  // curve slowdown (nTune, Curve): 0 basic (as the phone ROM), 1 map near a maneuver, 2 map
    {"CarFingerprints", {PERSISTENT, STRING}},
    {"SendCarParamLogs", {PERSISTENT, STRING}},
    {"NpilotLogging", {PERSISTENT, BOOL}},
    {"NpilotRecordVideo", {PERSISTENT, BOOL}},
    {"JetlinkAddress", {PERSISTENT, STRING}},
    {"JetlinkPeer", {PERSISTENT, STRING}},
    {"JetlinkPick", {PERSISTENT, STRING}},    // JSON {sha256, name, at}: the big model chosen on the phone (selfdrive/modeld/remote_model.py ModelChoice)
    {"JetlinkModels", {PERSISTENT, STRING}},  // JSON {ready, names, now}: the big models that the server had last
    {"JetlinkStatus", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, STRING}},
    // GC pilot: HUD phone link (s20/hud/remote_hud.py) and nav app data (s20/navi/navid.py)
    {"S20Hud", {PERSISTENT, BOOL, "0"}},
    {"S20NaviApp", {PERSISTENT, INT, "4"}},
    {"S20NaviAppLast", {PERSISTENT, INT, "1"}},   // the nav app used last, kept while S20NaviApp is 4 (Auto) and none sends
    {"S20BrightnessAuto", {PERSISTENT, BOOL, "0"}},
    {"S20Brightness", {PERSISTENT, INT, "100"}},
    // GC pilot: the stock HUD's turn-by-turn on the M-CAN (s20/hud/mcan_hud.py, as g_blinker)
    {"McanHudTbt", {PERSISTENT, BOOL, "0"}},
    {"McanHudClock", {PERSISTENT, BOOL, "1"}},
    {"McanHudEta", {PERSISTENT, BOOL, "1"}},
    {"McanHudSignalTime", {PERSISTENT, BOOL, "1"}},
    {"McanHudLeadGo", {PERSISTENT, BOOL, "1"}},
    {"McanHudCameraText", {PERSISTENT, BOOL, "1"}},
    {"McanHudSignalStopGo", {PERSISTENT, BOOL, "1"}},
    // GC pilot: Cruise panel, g_blinker's auto-resume (s20/controls/cruise_resume.py) and the nav speed cap
    // (s20/navi/planner_hook.py); defaults as s20/navi/params_extra.py
    {"AutoResumeFromGas", {PERSISTENT, INT, "1"}},
    {"AutoResumeFromGasSpeedMode", {PERSISTENT, INT, "0"}},
    {"AutoGasTokSpeed", {PERSISTENT, INT, "30"}},
    {"AutoGasResumeGuard", {PERSISTENT, BOOL, "1"}},
    {"AutoGasTapSpeedIncrement", {PERSISTENT, INT, "5"}},
    {"AutoResumeFromBrakeRelease", {PERSISTENT, BOOL, "0"}},
    {"AutoResumeFromBrakeCarSpeed", {PERSISTENT, INT, "30"}},
    {"AutoResumeFromBrakeReleaseDist", {PERSISTENT, INT, "10"}},
    // cruise on near a lead (s20/controls/cruise_resume.py), the road limit set speed (s20/controls/cruise_auto.py);
    // both off by default
    {"AutoCruiseOnLead", {PERSISTENT, BOOL, "0"}},
    {"CruiseOnDist", {PERSISTENT, INT, "400"}},
    {"AutoSpeedUptoRoadSpeedLimit", {PERSISTENT, INT, "0"}},
    {"AutoRoadSpeedLimitOffset", {PERSISTENT, INT, "-1"}},
    {"AutoRoadSpeedAdjust", {PERSISTENT, INT, "0"}},  // the reference's; s20/navi/params_extra.py migrate_road_adjust_ref() 50 -> 0
    {"S20NaviSpeedCtrl", {PERSISTENT, BOOL, "1"}},
    {"AutoNaviSpeedBumpSpeed", {PERSISTENT, INT, "35"}},
    {"AutoNaviSpeedSafetyFactor", {PERSISTENT, INT, "105"}},
    {"AutoNaviSpeedCtrlEnd", {PERSISTENT, INT, "6"}},
    {"AutoNaviSpeedDecelRate", {PERSISTENT, INT, "120"}},
    {"AutoNaviRearCameraHoldDistance", {PERSISTENT, INT, "100"}},  // m, s20/navi/params_extra.py  // 0.01 m/s^2, s20/navi/params_extra.py
    {"AutoNaviSectionBoost", {PERSISTENT, INT, "10"}},  // km/h over the section speed while the average is low, 0 off
    {"S20NaviCamDefaults2", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_camera_defaults() done (no default: missing until then)
    {"S20NaviCamRef1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_camera_ref() done (no default: missing until then)
    {"S20CurveMode1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_curve_mode() done (no default: missing until then)
    {"S20CurveRef1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_curve_ref() done (no default: missing until then)
    {"S20CurveRom1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_curve_rom() done (no default: missing until then)
    {"S20RoadAdjustRef1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_road_adjust_ref() done (no default: missing until then)
    {"S20AutospeedOn1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_autospeed_on() done (no default: missing until then)
    {"S20AtcOnOff1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_atc_on_off() done (no default: missing until then)
    {"S20LongRefDefaults2", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_long_ref_defaults() done (no default: missing until then)
    {"S20CruiseMaxRef1", {PERSISTENT, INT}},  // s20/navi/params_extra.py migrate_cruise_max_ref() done (no default: missing until then)
    // the reference's lane change and auto turn control (selfdrive/controls/lib/desire_helper.py, s20/navi/atc.py)
    {"LaneChangeNeedTorque", {PERSISTENT, INT, "0"}},
    {"LaneChangeDelay", {PERSISTENT, INT, "0"}},
    {"LaneChangeBsd", {PERSISTENT, INT, "0"}},
    {"LaneChangeSpeedMin", {PERSISTENT, INT, "30"}},  // km/h, the driver's lane change (lever, remote, voice)
    {"AtcLaneChangeSpeedMin", {PERSISTENT, INT, "30"}},  // km/h, the auto turn control's lane change
    {"AutoTurnControl", {PERSISTENT, INT, "0"}},  // ATC on (1) / off (0); 0-3 until 2026-12-19 (S20AtcOnOff1)
    {"AutoTurnControlMode", {PERSISTENT, INT, "2"}},  // with ATC on: 0 steering, 1 speed, 2 steering and speed
    {"AutoTurnControlSpeedTurn", {PERSISTENT, INT, "20"}},
    {"AutoTurnControlTurnEnd", {PERSISTENT, INT, "6"}},
    // g_blinker Bluetooth remote (s20/glb/bt_remote.py)
    {"BtRemoteEnabled", {PERSISTENT, INT, "0"}},
    {"BtRemoteDevice", {PERSISTENT, STRING}},
    {"Timezone", {PERSISTENT, STRING, "Asia/Seoul"}},
    {"BtRemoteMapping", {PERSISTENT, STRING}},
    {"BtRemoteStatus", {PERSISTENT, STRING}},
    {"GcWebPassword", {PERSISTENT, STRING}},  // GC web's password, made once (s20/web/gcweb.py), shown under Network
    {"GcWebShell", {PERSISTENT, BOOL, "0"}},  // GC web runs typed commands (s20/web/shell.py), switched only under Network
    {"BtRemoteLearn", {CLEAR_ON_MANAGER_START, STRING}},
    // GC pilot: the reference planner's settings (longitudinal planner, longcontrol, curve speed), its defaults
    {"TFollowGap1", {PERSISTENT, INT, "100"}},  // 0.01 s, the phone ROM's 1.0 / 1.2 / 1.5 / 1.8 s by the distance button's gap
    {"TFollowGap2", {PERSISTENT, INT, "120"}},
    {"TFollowGap3", {PERSISTENT, INT, "150"}},
    {"TFollowGap4", {PERSISTENT, INT, "180"}},
    {"TFollowDecelBoost", {PERSISTENT, INT, "0"}},
    // the reference's lateral settings (its defaults; AlwaysLateral off here)
    {"SteerActuatorDelay", {PERSISTENT, INT, "0"}},
    {"LatSmoothSec", {PERSISTENT, INT, "13"}},
    // the reference's lane mode (its defaults: off at UseLaneLineSpeed 0) and its lateral MPC weights
    {"UseLaneLineSpeed", {PERSISTENT, INT, "0"}},
    {"UseLaneLineCurveSpeed", {PERSISTENT, INT, "0"}},
    {"AdjustLaneOffset", {PERSISTENT, INT, "0"}},
    {"PathOffset", {PERSISTENT, INT, "0"}},
    {"LatMpcPathCost", {PERSISTENT, INT, "200"}},
    {"LatMpcMotionCost", {PERSISTENT, INT, "7"}},
    {"LatMpcAccelCost", {PERSISTENT, INT, "120"}},
    {"LatMpcJerkCost", {PERSISTENT, INT, "4"}},
    {"LatMpcSteeringRateCost", {PERSISTENT, INT, "7"}},
    {"LatMpcInputOffset", {PERSISTENT, INT, "4"}},
    {"LateralTorqueCustom", {PERSISTENT, INT, "0"}},
    {"LateralTorqueAccelFactor", {PERSISTENT, INT, "2500"}},
    {"LateralTorqueFriction", {PERSISTENT, INT, "100"}},
    {"LateralTorqueKpV", {PERSISTENT, INT, "100"}},
    {"LateralTorqueKiV", {PERSISTENT, INT, "10"}},
    {"LateralTorqueKf", {PERSISTENT, INT, "100"}},
    {"LateralTorqueKd", {PERSISTENT, INT, "0"}},
    {"CustomSteerMax", {PERSISTENT, INT, "0"}},
    {"CustomSteerDeltaUp", {PERSISTENT, INT, "0"}},
    {"CustomSteerDeltaDown", {PERSISTENT, INT, "0"}},
    {"CustomSteerDeltaUpLC", {PERSISTENT, INT, "0"}},
    {"CustomSteerDeltaDownLC", {PERSISTENT, INT, "0"}},
    {"CustomSR", {PERSISTENT, INT, "0"}},
    {"SteerRatioRate", {PERSISTENT, INT, "100"}},
    {"NNFF", {PERSISTENT, INT, "0"}},
    {"NNFFLite", {PERSISTENT, INT, "0"}},
    {"MaxAngleFrames", {PERSISTENT, INT, "89"}},
    {"AlwaysLateral", {PERSISTENT, INT, "0"}},
    {"LatSuspendAngleDeg", {PERSISTENT, INT, "300"}},
    {"SpeedTFFactor", {PERSISTENT, INT, "10"}},
    // the reference planner's top accel by speed (0.01 m/s^2); the driving plan uses the phone ROM's Hyundai gas limits
    {"CruiseMaxVals0", {PERSISTENT, INT, "180"}},
    {"CruiseMaxVals1", {PERSISTENT, INT, "140"}},
    {"CruiseMaxVals2", {PERSISTENT, INT, "100"}},
    {"CruiseMaxVals3", {PERSISTENT, INT, "50"}},
    {"CruiseMaxVals4", {PERSISTENT, INT, "15"}},
    {"CruiseMaxVals5", {PERSISTENT, INT, "10"}},
    {"CruiseMaxVals6", {PERSISTENT, INT, "10"}},
    {"LeadAccelResponse", {PERSISTENT, INT, "0"}},
    {"LeadAccelResponseTF1", {PERSISTENT, INT, "-1"}},
    {"LeadAccelResponseTF2", {PERSISTENT, INT, "-1"}},
    {"LeadAccelResponseTF3", {PERSISTENT, INT, "-1"}},
    {"LeadAccelResponseTF4", {PERSISTENT, INT, "-1"}},
    {"DynamicTFollowLC", {PERSISTENT, INT, "100"}},
    {"AChangeCostStarting", {PERSISTENT, INT, "10"}},
    {"TrafficStopDistanceAdjust", {PERSISTENT, INT, "-150"}},
    {"TrafficLightDetectMode", {PERSISTENT, INT, "2"}},  // no longer read: the signal alerts are always on (stop and go)
    {"StopDistanceGc", {PERSISTENT, INT, "550"}},  // 0.01 m
    {"CruiseEcoControl", {PERSISTENT, INT, "2"}},  // km/h over the set speed, the reference's
    {"VehicleNaviJunctionAssist", {PERSISTENT, BOOL, "0"}},
    {"LongActuatorDelay", {PERSISTENT, INT, "20"}},  // 0.01 s
    {"VEgoStopping", {PERSISTENT, INT, "50"}},  // 0.01 m/s
    {"StoppingAccel", {PERSISTENT, INT, "-50"}},  // 0.01 m/s^2
    {"AutoCurveSpeedFactor", {PERSISTENT, INT, "100"}},  // % as the reference (the lane vision turn speed, gcMan.vTurnSpeed); s20/navi/params_extra.py migrate_curve_mode() 155 -> 120, migrate_curve_ref() 120 -> 100
    {"AutoCurveSpeedLowerLimit", {PERSISTENT, INT, "30"}},
    {"CurveCenter", {PERSISTENT, BOOL, "1"}},  // a light push to the lane's middle in curves (curve_center.py)
    {"Autospeed", {PERSISTENT, BOOL, "1"}},  // the driving model sets the speed too; off: the car ahead and the set speed only
    {"SignalStart", {PERSISTENT, INT, "0"}},  // the start from a stop for a light: 0 by itself, 1 a notice only, the gas starts (selfdrive/controls/lib/signal_start.py)
    {"SignalCamera", {PERSISTENT, INT, "0"}},  // traffic lights by the road camera, found on the Jetson: 0 off, 1 shown only, 2 holds the start at a red, 3 slows down for one too (selfdrive/modeld/signal_light)
    {"ParallaxMode", {PERSISTENT, INT, "0"}},  // selfdrive/modeld/parallax with its model on the Jetson: 0 off, 1 recorded only, 2 slows down and stops, 3 steers too, 4 by itself where it helps
    {"ParallaxOn", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL, "0"}},  // the button on the driving screen (2 .. 4), not set at every start, which is on
    {"LeadCatchup", {PERSISTENT, BOOL, "1"}},  // follow a radar lead that pulls away while the model holds its speed
    {"TunnelGapPercent", {PERSISTENT, INT, "20"}},  // % more following distance in a tunnel, 0 none
    {"CurveExtraBrake", {PERSISTENT, INT, "50"}},  // 0.01 m/s^2 more braking for a sharp curve (nTune, Curve), the phone ROM's 0.5
    {"LeadStartLevel", {PERSISTENT, INT, "3"}},  // the start behind a lead (nTune, Long control): 1 calm .. 5 at once, controls/lib/lead_start.py
    {"MapTurnSpeedFactor", {PERSISTENT, INT, "90"}},
    {"AutoCurveSpeedDecelRate", {PERSISTENT, INT, "0"}},
    // GC pilot: g_blinker's Genesis DH B-CAN ESP32 blinker (s20/glb/bcan_blinker.py)
    {"DhBcanBlinker", {PERSISTENT, BOOL, "0"}},
    {"DhBcanBlinkerCancel", {PERSISTENT, BOOL, "0"}},
    {"DhBcanBlinkerHold", {PERSISTENT, BOOL, "0"}},
    // GC pilot: the driving screen, 1 g_blinker's layout (selfdrive/ui/qt/onroad/glb_hud.cc), 0 the earlier HUD
    {"S20GlbOnroad", {PERSISTENT, INT, "1"}},
    {"S20ShowLeftHud", {PERSISTENT, INT, "1"}},
    {"S20ShowNaviPanel", {PERSISTENT, INT, "1"}},
    // g_blinker's map above the nav panel (glb_hud.cc drawNaviMap, s20/navi/navid.py): near a turn, or the whole route
    // GC pilot: only the engage and disengage sounds (selfdrive/ui/soundd.py)
    {"SoundEngageOnly", {PERSISTENT, BOOL, "0"}},
    {"ShowGearAnimation", {PERSISTENT, INT, "1"}},
    {"ShowPathStatusColor", {PERSISTENT, INT, "1"}},
    {"EonClusterHudFps", {PERSISTENT, INT, "10"}},
    {"EonClusterHudMapFps", {PERSISTENT, INT, "3"}},
    {"EonClusterHudBrightness", {PERSISTENT, INT, "0"}},
    {"EonClusterHudDayBrightness", {PERSISTENT, INT, "65"}},
    {"EonClusterHudNightBrightness", {PERSISTENT, INT, "35"}},
    {"EonClusterHudJpegQuality", {PERSISTENT, INT, "55"}},
    {"EonClusterHudMapScaleTmap", {PERSISTENT, INT, "70"}},
    {"EonClusterHudMapScaleKakao", {PERSISTENT, INT, "70"}},
    {"EonClusterHudMapScaleNaver", {PERSISTENT, INT, "70"}},
    {"EonClusterHudGuardrail", {PERSISTENT, INT, "1"}},
    {"EonClusterHudHaze", {PERSISTENT, INT, "55"}},
    {"EonClusterHudRoadZ", {PERSISTENT, INT, "100"}},
    {"EonClusterHudPitchDyn", {PERSISTENT, INT, "60"}},
    {"EonClusterHudViewPitch", {PERSISTENT, INT, "0"}},
    {"EonClusterHudTmapIcon", {PERSISTENT, INT, "0"}},
    {"EonClusterHudJunction", {PERSISTENT, INT, "2"}},
    {"EonClusterHudInfoBox", {PERSISTENT, INT, "1"}},
    {"EonClusterHudTheme", {PERSISTENT, INT, "0"}},
    {"EonClusterHudOrientation", {PERSISTENT, INT, "0"}},
    {"EonClusterHudMirror", {PERSISTENT, INT, "0"}},
    {"EonClusterHudPathFlip", {PERSISTENT, INT, "0"}},
    {"EonClusterHudLanguage", {PERSISTENT, INT, "0"}},
    {"EonClusterHudRadarInfo", {PERSISTENT, INT, "4"}},
    {"EonClusterHudNavRoute", {PERSISTENT, INT, "1"}},
};
