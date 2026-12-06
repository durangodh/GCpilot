#!/usr/bin/env python3
"""Put back the committed text files that a power loss filled with zero bytes (or left empty).

The S20 runs without a battery: power lost while git wrote the checkout (an update) can leave files of the right size
but full of 0 bytes. git still sees them as unchanged (same size and time as in its index), so a checkout does not
write them again, and the build stopped at "SyntaxError: source code string cannot contain null bytes" (2026-12-06).

git's own index (its list of the checkout's files) can be hit the same way: "index file corrupt" / "bad signature
0x00000000" (the submodules' indexes, 2026-12-06), and then every git command there fails. It is only a cache of the
checked-out commit: made again from HEAD (the files stay as they are), as autostart.sh's update does for the checkout.

Checks the tracked files of the checkout and of its submodules: a file whose committed version is text (no 0 byte)
but which has 0 bytes now, or is empty now, is removed and checked out again from git. Binary and git-lfs files are
left alone. Exit 0: nothing broken; 3: files or indexes put back (listed); 1: something git could not put back.

A git lock (index.lock) left by a git that stopped half way (power lost, or killed by a restart) blocks every later
git command there ("Unable to create .../index.lock: File exists"): removed once no git runs. One repair at a time
(launch_s20.sh's and one started by hand wait for each other).
  python3 s20/repair_checkout.py [repo]
"""
import fcntl
import os
import subprocess
import sys
import tempfile
import time

LFS_POINTER = b"version https://git-lfs"
PREPARED = "/root/.s20_prepared"  # launch_s20.sh: the commit the submodules and S20 patches were last made ready for
INDEX_BROKEN = ("index file corrupt", "bad signature", "index file smaller than expected", "bad index file")


def git(repo, *args, data=None):
  return subprocess.run(["git", "-C", repo, *args], input=data, capture_output=True, check=False)


def git_path(repo, name):
  path = git(repo, "rev-parse", "--git-path", name).stdout.decode().strip()
  return os.path.join(repo, path)  # relative to the repo, or absolute


def git_running():
  for pid in os.listdir("/proc"):
    if pid.isdigit():
      try:
        with open(f"/proc/{pid}/comm") as f:
          if f.read().startswith("git"):
            return True
      except OSError:
        pass
  return False


def free_lock(repo, wait_s=60.0):
  """The repo's index.lock gone: waited for while a git runs (up to wait_s), removed once none does (left behind)."""
  lock = git_path(repo, "index") + ".lock"
  end = time.monotonic() + wait_s
  while os.path.exists(lock):
    if not git_running():
      try:
        os.remove(lock)
        print(f"repair_checkout: removed {lock} (left by a git that stopped half way)")
      except OSError:
        pass
      return
    if time.monotonic() > end:
      return
    time.sleep(0.5)


def ls_files(repo):
  """git ls-files -s -z, and whether git's index had to be made again first."""
  r = git(repo, "ls-files", "-s", "-z")
  err = r.stderr.decode(errors="replace").strip()
  if r.returncode == 0:
    return r.stdout, False
  if not any(m in err for m in INDEX_BROKEN):
    raise RuntimeError(f"{repo}: git ls-files: {err}")
  free_lock(repo)
  try:
    os.remove(git_path(repo, "index"))
  except OSError:
    pass
  r = git(repo, "reset", "-q")  # the index from HEAD; the files are not touched
  if r.returncode != 0:
    raise RuntimeError(f"{repo}: git index broken ({err}), made again: {r.stderr.decode(errors='replace').strip()}")
  r = git(repo, "ls-files", "-s", "-z")
  if r.returncode != 0:
    raise RuntimeError(f"{repo}: git ls-files after the index was made again: {r.stderr.decode(errors='replace').strip()}")
  return r.stdout, True


def suspects(listing, repo):
  """Tracked regular files (path, blob, missing) that now hold a 0 byte or nothing, or are gone."""
  out = []
  for entry in listing.split(b"\0"):
    if not entry:
      continue
    meta, path = entry.split(b"\t", 1)
    mode, blob, _stage = meta.split()
    if mode not in (b"100644", b"100755"):  # submodules, symlinks
      continue
    full = os.path.join(repo, os.fsdecode(path))
    try:
      with open(full, "rb") as f:
        data = f.read()
    except OSError:  # gone (e.g. removed here, and the checkout then failed): nothing on the phone deletes them
      out.append((os.fsdecode(path), blob.decode(), True))
      continue
    if not data or b"\0" in data:
      out.append((os.fsdecode(path), blob.decode(), False))
  return out


def broken(repo, found):
  """The suspects whose committed version is text (zero bytes or an empty file there is damage, not content), and
  the gone ones (but git-lfs files: a checkout without the lfs file would only write its pointer)."""
  if not found:
    return []
  r = git(repo, "cat-file", "--batch", data=b"".join(f"{blob}\n".encode() for _, blob, _ in found))
  res, buf = [], r.stdout
  for path, _blob, missing in found:
    header, _, buf = buf.partition(b"\n")
    parts = header.split()
    if len(parts) != 3:  # "<blob> missing": git's own copy is gone too
      res.append((path, missing))
      continue
    size = int(parts[2])
    content, buf = buf[:size], buf[size + 1:]
    if missing and not content.startswith(LFS_POINTER):
      res.append((path, True))
      continue
    if size == 0 or content.startswith(LFS_POINTER) or b"\0" in content:
      continue  # empty in git too, a git-lfs file (the checkout holds the real file), or binary
    res.append((path, False))
  return res


def repair(repo):
  """Files put back and those git could not put back ([(path, error)]), whether the index was made again, the listing"""
  free_lock(repo)
  listing, index_rebuilt = ls_files(repo)
  fixed, failed = [], []
  for path, missing in broken(repo, suspects(listing, repo)):
    try:
      os.remove(os.path.join(repo, path))  # same size and time as git's index: a plain checkout would skip it
    except OSError:
      pass
    for _ in range(3):
      r = git(repo, "checkout", "--", path)
      if r.returncode == 0 or b"index.lock" not in r.stderr:
        break
      free_lock(repo)  # another git at work here (or one that stopped half way): once it is done
    try:
      with open(os.path.join(repo, path), "rb") as f:
        ok = r.returncode == 0 and (missing or b"\0" not in f.read())  # a gone file may be binary
    except OSError:
      ok = False
    (fixed if ok else failed).append((path, r.stderr.decode(errors="replace").strip()))
  return fixed, failed, index_rebuilt, listing


def submodules(repo, listing):
  subs = []
  for entry in listing.split(b"\0"):
    if entry.startswith(b"160000 "):
      path = os.path.join(repo, os.fsdecode(entry.split(b"\t", 1)[1]))
      if os.path.exists(os.path.join(path, ".git")):
        subs.append(path)
  return subs


def main():
  top = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
  one = open(os.path.join(tempfile.gettempdir(), "s20_repair_checkout.lock"), "w")  # held until the end
  fcntl.flock(one, fcntl.LOCK_EX)
  any_fixed, any_failed = False, False
  repos = [top]
  while repos:
    repo = repos.pop(0)
    name = os.path.relpath(repo, top)
    try:
      fixed, failed, index_rebuilt, listing = repair(repo)
    except RuntimeError as e:
      print(f"repair_checkout: {e}")
      any_failed = True
      continue
    if repo == top:
      repos += submodules(top, listing)
    if index_rebuilt:
      print(f"repair_checkout: git index of {name} was broken (power lost while writing?), made again from HEAD")
      any_fixed = True
    for path, _ in fixed:
      print(f"repair_checkout: put back {os.path.normpath(os.path.join(name, path))} (zero bytes or gone, power lost while writing?)")
    for path, err in failed:
      print(f"repair_checkout: FAIL {os.path.normpath(os.path.join(name, path))}: still broken {err}")
    any_fixed |= bool(fixed)
    any_failed |= bool(failed)
  if any_fixed:
    os.sync()  # what was put back on the flash now (no battery: it could be lost again otherwise)
  if any_fixed and len(sys.argv) < 2:
    # a patched submodule file put back as committed: the S20 patches go in again at the next start (launch_s20.sh),
    # also when this was run by hand
    try:
      os.remove(PREPARED)
    except OSError:
      pass
  return 1 if any_failed else 3 if any_fixed else 0


if __name__ == "__main__":
  sys.exit(main())
