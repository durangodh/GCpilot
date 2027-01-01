using Cxx = import "/include/c++.capnp";
$Cxx.namespace("cereal");

@0xb526ba661d550a59;

# custom.capnp: a home for empty structs reserved for custom forks
# These structs are guaranteed to remain reserved and empty in mainline
# cereal, so use these if you want custom events in your fork.

# DO rename the structs
# DON'T change the identifier (e.g. @0x81c2f05a394cf4af)

# navigation turn-by-turn state for the auto turn control and the lane change helper (the reference)
struct GcMan @0x81c2f05a394cf4af {
	activeGc @0 : Int32;
	nRoadLimitSpeed @1 : Int32;
	remote @2 : Text;
	xSpdType @3 : Int32;
	xSpdLimit @4 : Int32;
	xSpdDist @5 : Int32;
	xSpdCountDown @6 : Int32;
	xTurnInfo @7 : Int32;
	xDistToTurn @8 : Int32;
	xTurnCountDown @9 : Int32;
	atcType @10 : Text;
	vTurnSpeed @11 : Int32;
	szPosRoadName @12 : Text;
	szTBTMainText @13 : Text;
	desiredSpeed @14 : Int32;
	desiredSource @15 : Text;
	gcCmdIndex @16 : Int32;
	gcCmd @17 : Text;
	gcArg @18 : Text;
	xPosLat @19 : Float32;
	xPosLon @20 : Float32;
	xPosAngle @21 : Float32;
	xPosSpeed @22 : Float32;
	trafficState @23 : Int32;
	nGoPosDist @24 : Int32;
	nGoPosTime @25 : Int32;
	szSdiDescr @26 : Text;
	naviPaths @27 : Text;
	leftSec @28 : Int32;
	vehicleNaviActive @29 : Bool;
	vehicleNaviSpeed @30 : Int32;
	vehicleNaviSectionActive @31 : Bool;
	vehicleNaviAvailable @32 : Bool;
	positionFixMonoTime @33 : UInt64; # original fix receipt, never renewed by dead reckoning
	positionMonoTime @34 : UInt64; # time of the fused/predicted position
	positionSource @35 :Text;
	positionHeadingValid @36 :Bool;
	vehicleNaviCurveCurrentSpeed @37 : Float32; # distance-adjusted 0x094/0x4BA/0x098 curve candidate at current position, kph; 0 when unavailable
	vehicleNaviCurveIsRamp @38 : Bool; # true when the active curve candidate comes from a 0x098 branch ramp
	vehicleNaviJunctionType @39 : UInt8; # 0 none, 1 diverge/fork, 2 merge
	vehicleNaviJunctionSide @40 : UInt8; # 0 unknown, 1 left, 2 right
	vehicleNaviJunctionDistance @41 : Int32; # meters to junction (0 while inside taper zone)
	externalRouteActive @42 : Bool; # connected TBT/route owner; excludes Waze speed-only input
	vehicleNaviAtcActive @43 : Bool; # current ATC guidance comes from stock navigation
}

# GC pilot: the lane change / auto turn control blinker bridge (s20/glb/modeld_hook.py in modeld -> the ESP32 blinker, the HUD)
struct S20Noo @0xaedffd8f31e7b55d {
  active @0 :Bool;                    # the auto turn control acts now (DesireHelper atc_active 1)
  nooTurnDirection @1 :Int8;          # -1 left, 1 right: the auto turn control's turn desire
  nooLaneChangeDirection @2 :Int8;    # -1 / 1 the auto turn control's lane change (virtual blinker)
  nooCurrentLane @3 :Int8;            # unused (the NOO lane counting was removed)
  nooTargetLane @4 :Int8;
  nooCameraLaneCount @5 :Int8;
  nooRouteLaneCount @6 :Int8;
  nooLaneChangeReason @7 :Text;       # the reference's atcType
  remoteDirection @8 :Int8;           # unused
  desire @9 :UInt8;
  poseTrusted @10 :Bool;              # unused
  nooDriverCancel @11 :Bool;          # the driver's blinker against the auto turn control (atc_active 2)
  overtakeState @12 :Int8;            # unused (the overtake was removed)
  overtakeReason @13 :Text;
  mapBlend @14 :Float32;              # unused (the route steering was removed)
  mapCurvature @15 :Float32;          # the route's curvature the car reaches after the steering lag, 1/m, left +
  mapReason @16 :Text;                # "map" while it blends, else why not
  mapSteerMode @17 :Int8;             # unused
  blinkerTurnArmedDEPRECATED @18 :Int8;  # the low speed blinker turns were removed
  blinkerTurnDirectionDEPRECATED @19 :Int8;
  blinkerTurnCountDEPRECATED @20 :UInt16;
  gapSeekKph @21 :Float32;            # unused (the gap seek was removed)
}

# GC pilot: the small network beside the big model (selfdrive/modeld/parallax), modeld -> plannerd, controlsd
struct S20Parallax @0xf35cc4560bbf6ec2 {
  mode @0 :UInt8;            # ParallaxMode: 1 recorded only, 2 slows down and stops, 3 steers too, 4 both by itself where it helps
  frameId @1 :UInt32;
  accel @2 :Float32;         # m/s^2, what it would do
  curvature @3 :Float32;     # 1/m, right positive
  shouldStop @4 :Bool;
  executionTime @5 :Float32; # s
  side @6 :Bool;             # it saw the wide camera's sides
  audio @7 :Bool;            # it heard the microphone
  jetson @8 :Bool;           # worked out on the Jetson, else on the phone
}

# GC pilot: the traffic lights in the road camera's picture, found on the Jetson (selfdrive/modeld/signal_light), signal_lightd -> plannerd, the screen
struct S20SignalLight @0xda96579883444c35 {
  state @0 :UInt8;           # 0 no Jetson there, 1 resting (in P), 2 watching
  session @1 :UInt64;        # another one: the lights' numbers start again and nothing seen before counts
  frameId @2 :UInt32;
  timestampEof @3 :UInt64;   # the picture's, by the messages' clock
  lights @4 :List(Light);
  inputAge @5 :Float32;      # s, the picture's when it was taken up
  resultAge @6 :Float32;     # s, and when the answer was there
  cpuTime @7 :Float32;       # s, the Jetson's
  stopped @8 :Bool;          # the car stands in D
  waiting @9 :Bool;          # at a red light: looks more often

  struct Light {
    id @0 :UInt32;
    x1 @1 :Int16;            # px in the recognition's picture, 1344x760 (s20/jetson/light/wire.py)
    y1 @2 :Int16;
    x2 @3 :Int16;
    y2 @4 :Int16;
    state @5 :UInt8;         # 0 unknown, 1 red, 2 green: seen for some pictures in a row; a green only where it was red
    shown @6 :UInt8;         # for the screen: a dim green too
    raw @7 :UInt8;           # this picture alone
    dimGreen @8 :Bool;
    age @9 :Float32;         # s, since it was seen last
    observations @10 :UInt32;
    seenRed @11 :Bool;
    source @12 :Text;        # how it was found
    quality @13 :Float32;
    redScore @14 :Float32;
    greenScore @15 :Float32;
    coreDiameter @16 :UInt8; # px, a lamp at night
    matchScore @17 :Float32;
    carLamp @18 :Bool;       # too low for a traffic light: a car's lamp (geometry.py)
  }
}

struct CustomReserved4 @0x80ae746ee2596b11 {
}

struct CustomReserved5 @0xa5cd762cd951a455 {
}

struct CustomReserved6 @0xf98d843bfd7004a3 {
}

struct CustomReserved7 @0xb86e6369214c01c8 {
}

struct CustomReserved8 @0xf416ec09499d9d19 {
}

struct CustomReserved9 @0xa1680744031fdb2d {
}

struct CustomReserved10 @0xcb9fd56c7057593a {
}

struct CustomReserved11 @0xc2243c65e0340384 {
}

struct CustomReserved12 @0x9ccdc8676701b412 {
}

struct CustomReserved13 @0xcd96dafb67a082d0 {
}

struct CustomReserved14 @0xb057204d7deadf3f {
}

struct CustomReserved15 @0xbd443b539493bc68 {
}

struct CustomReserved16 @0xfc6241ed8877b611 {
}

struct CustomReserved17 @0xa30662f84033036c {
}

struct CustomReserved18 @0xc86a3d38d13eb3ef {
}

struct CustomReserved19 @0xa4f1eb3323f5f582 {
}
