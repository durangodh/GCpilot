#!/bin/bash
# Apply the S20 patches to submodules: s20/patches/<name>_*.patch goes into <name>_repo (tinygrad_repo, msgq_repo),
# or <name> when there is no such directory (panda).
# Safe to run more than once: the patched files are reset to the submodule's commit first.
cd "$(dirname "$0")/.." || exit 1
for p in s20/patches/*.patch; do
  name="$(basename "$p" | cut -d_ -f1)"
  sub="${name}_repo"
  [ -d "$sub" ] || sub="$name"  # panda has no _repo suffix
  files=$(grep '^+++ b/' "$p" | sed 's|^+++ b/||')
  # files the patch adds (--- /dev/null, e.g. panda's STM32F4 sources for the black panda) are removed, the rest reset
  added=$(awk '/^--- \/dev\/null/ { getline; sub(/^\+\+\+ b\//, ""); print }' "$p")
  for f in $added; do rm -f "$sub/$f"; done
  existing=$(for f in $files; do echo "$added" | grep -qxF "$f" || echo "$f"; done)
  [ -z "$existing" ] || git -C "$sub" checkout -- $existing || { echo "FAIL: reset $sub: $existing"; exit 1; }
  git -C "$sub" apply "$PWD/$p" && echo "applied: $p -> $sub" || { echo "FAIL: $p does not apply to $sub"; exit 1; }
done
