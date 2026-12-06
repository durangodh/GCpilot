#!/bin/bash
# s20halcam (s20/android/cam), the native camera HAL bridge: built with the Android NDK, with the camera HAL's binder
# interfaces generated from the same AIDL files as the Java bridge's (s20/android/aidl/src) for the NDK backend.
#   NDK=.../android-ndk-r27c AIDL=.../build-tools/aidl bash s20/android/cam/build.sh
# The binary is committed (the phone has no NDK); s20halcam.src.sha256 says which sources it was built from
# (s20/android/tests/test_s20halcam.py checks it). The generated code is not kept.
set -e
cd "$(dirname "$0")"
: "${NDK:?set NDK to the Android NDK (r27c)}"
: "${AIDL:?set AIDL to build-tools/aidl}"
BIN=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin
CXX=$BIN/aarch64-linux-android30-clang++
gen=$(mktemp -d)
trap 'rm -rf "$gen"' EXIT

# the camera HAL's stable AIDL interfaces (versions and hashes as s20/android/aidl/gen.sh), NDK backend
J="--lang=ndk --structured --stability=vintf --min_sdk_version=30 -I ../aidl/src -o $gen/src -h $gen/inc"
$AIDL $J --version=1 --hash=ef5889d8da1473ff5dfc481b9ce32a3f173ea048 $(find ../aidl/src/android/hardware/camera/device -name '*.aidl')
$AIDL $J --version=1 --hash=5904a53ea55472ca9b45b731cb148c65d1090ba5 $(find ../aidl/src/android/hardware/camera/provider -name '*.aidl')
$AIDL $J $(find ../aidl/src/android/hardware/camera/common ../aidl/src/android/hardware/camera/metadata ../aidl/src/android/hardware/common ../aidl/src/android/hardware/graphics -name '*.aidl')

# BINDER_STABILITY_SUPPORT: the callback binder marked VINTF (include/android/binder_stability.h, shim.cc)
FLAGS="-std=c++17 -O2 -fPIE -ffp-contract=off -ffunction-sections -fdata-sections -DBINDER_STABILITY_SUPPORT -Iinclude -I$gen/inc"
mkdir -p "$gen/obj"
# enums are headers only (their .cpp files are empty placeholders)
grep -L "intentionally left blank" $(find "$gen/src" -name '*.cpp') | \
  xargs -P "$(nproc)" -I{} sh -c 'o="$1/obj/$(echo "$2" | md5sum | cut -c1-12).o"; '"$CXX $FLAGS"' -w -c "$2" -o "$o"' _ "$gen" {}
$CXX $FLAGS -Wall -Wextra -Werror -c halcam.cc -o "$gen/obj/halcam.o"
$CXX $FLAGS -Wall -Wextra -Werror -c shim.cc -o "$gen/obj/shim.o"
$CXX -fPIE -pie -static-libstdc++ -s -Wl,--gc-sections -Wl,--build-id=none -o s20halcam "$gen"/obj/*.o -lbinder_ndk -lnativewindow -ldl
cat halcam.cc shim.cc shim.h metadata.h nightae.h plan.h commaae.h include/android/binder_stability.h | sha256sum | cut -d' ' -f1 > s20halcam.src.sha256
ls -l s20halcam
