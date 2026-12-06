#!/bin/bash
# Download everything a new commit needs, without touching the checkout openpilot runs from (like comma's updater,
# which stages the update beside the running one): the commit's git lfs files and the submodule commits it records.
# The later pull and submodule checkout (autostart.sh update now: the settings' 업데이트 적용) then need no network.
#   bash s20/stage_update.sh <commit>       (after git fetch)
cd "$(dirname "$0")/.." || exit 1
new=${1:?commit}
git cat-file -e "$new^{commit}" || { echo "stage: $new not fetched"; exit 1; }
# comma's big-GPU models are never used here (lfs.fetchexclude)
git config lfs.fetchexclude 'openpilot/selfdrive/modeld/models/big_*'
if git lfs version > /dev/null 2>&1; then
  timeout 600 git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60 lfs fetch origin "$new" > /dev/null || { echo "stage: lfs fetch failed"; exit 1; }
fi
git ls-tree -r "$new" | awk '$2 == "commit" {print $3, $4}' | while read -r sha path; do
  [ -e "$path/.git" ] || continue  # a submodule this checkout does not use
  if ! git -C "$path" cat-file -e "$sha^{commit}" 2>/dev/null; then
    echo "stage: $path -> $sha"
    timeout 600 git -C "$path" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60 fetch -q --depth 1 origin "$sha" \
      || { echo "stage: $path $sha fetch failed"; exit 1; }
  fi
  # under a ref: git submodule update fetches again (network) a commit no ref reaches
  git -C "$path" update-ref refs/s20/staged "$sha" || exit 1
done || exit 1
echo "stage: $new ready"
