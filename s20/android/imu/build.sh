#!/bin/bash
# Build s20imu (arm64, Android 11+) with the Android NDK; the binary is committed beside its sources, like s20cam.jar:
#   NDK=.../android-ndk-r27c bash s20/android/imu/build.sh
# s20imu.src.sha256: the sources it was built from (a test checks it was built again after they changed).
set -e
cd "$(dirname "$0")"
: "${NDK:?set NDK (the Android NDK folder)}"
CC=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android30-clang
"$CC" -std=c11 -O2 -Wall -Wextra -Werror -fPIE -pie -s -Wl,--build-id=none -o s20imu s20imu.c -landroid
chmod 755 s20imu
cat s20imu.c ring.h stream.h | sha256sum | cut -d' ' -f1 > s20imu.src.sha256
echo "built $(pwd)/s20imu ($(stat -c %s s20imu) bytes)"
