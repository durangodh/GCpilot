#!/usr/bin/env python3
"""
SSH into the phone ROM's openpilot (its Ubuntu chroot) like an EON, as GC pilot's S20 setup did: sshd on port 8022,
root, keys only, while the SshEnabled setting is on (settings -> network). Allowed keys: comma's setup key (APM and the
comma tools use it, as on an EON) and the GitHub keys from the settings (GithubSshKeys).
openssh-server is installed once (needs the internet). Log: /dev/shm/gc_ssh.log
APM (APilotMan) works as on an EON: s20/ssh/apm_setup.sh (/data/params, the "comma" login, reboot) and
selfdrive/apilot.json + apilot.py (its settings list).
"""
import os
import pwd
import shutil
import subprocess
import time

from s20.brightnessd import ROM_MARKER

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "ssh", "sshd_config")
APM_SETUP = os.path.join(HERE, "ssh", "apm_setup.sh")
BASEDIR = os.path.dirname(HERE)
COMMA_KEY = os.path.join(HERE, "ssh", "comma_setup.pub")
KEYS_FILE = "/dev/shm/gc_ssh_authorized_keys"
LOG = "/dev/shm/gc_ssh.log"
SSHD = "/usr/sbin/sshd"
LOOP_S = 5.0
INSTALL_RETRY_S = 300.0


def as_root(argv):
  return argv if os.geteuid() == 0 else ["sudo", "-n"] + argv


def keys_text(github_keys) -> str:
  try:
    with open(COMMA_KEY) as f:
      comma = f.read().strip()
  except OSError:
    comma = ""
  if isinstance(github_keys, bytes):
    github_keys = github_keys.decode("utf-8", "replace")
  return "\n".join(k for k in (comma, (github_keys or "").strip()) if k) + "\n"


def write_keys(text: str) -> None:
  try:
    with open(KEYS_FILE) as f:
      if f.read() == text:
        return
  except OSError:
    pass
  tmp = KEYS_FILE + ".tmp"
  with open(tmp, "w") as f:
    f.write(text)
  os.chmod(tmp, 0o644)
  os.replace(tmp, KEYS_FILE)


def log(msg: str) -> None:
  try:
    with open(LOG, "a") as f:
      f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")
  except OSError:
    pass


def run(argv, timeout=600) -> bool:
  try:
    with open(LOG, "a") as out:
      return subprocess.run(as_root(argv), stdout=out, stderr=subprocess.STDOUT, timeout=timeout,
                            env=dict(os.environ, DEBIAN_FRONTEND="noninteractive")).returncode == 0
  except (OSError, subprocess.TimeoutExpired):
    return False


def params_root() -> str:
  root = os.environ.get("PARAMS_ROOT")
  if root:
    return root
  from openpilot.system.hardware.hw import Paths
  return os.path.join(Paths.comma_home(), "params")


def apm_setup_argv() -> list[str]:
  return ["sh", APM_SETUP, BASEDIR, pwd.getpwuid(os.getuid()).pw_name, params_root()]


_apm_done = False


def prepare() -> bool:
  """openssh-server, its run directory and host keys; True when sshd can start"""
  if not (os.path.exists(SSHD) or shutil.which("sshd")):
    log("installing openssh-server")
    if not run(["apt-get", "install", "-y", "-q", "openssh-server"]):
      run(["apt-get", "update", "-q"])
      if not run(["apt-get", "install", "-y", "-q", "openssh-server"]):
        log("openssh-server install failed (internet?)")
        return False
  run(["mkdir", "-p", "/run/sshd"], timeout=10)
  if not os.path.exists("/etc/ssh/ssh_host_ed25519_key"):
    run(["ssh-keygen", "-A"], timeout=60)
  global _apm_done
  if not _apm_done:
    try:
      _apm_done = run(apm_setup_argv(), timeout=60)
    except Exception as e:  # APM is extra: SSH starts anyway
      log(f"apm setup: {e}")
    if not _apm_done:
      log("apm setup failed")
  return True


def main():
  if not os.path.exists(ROM_MARKER):
    return
  from openpilot.common.params import Params
  params = Params()
  run(["pkill", "-f", f"sshd -D -e -f {CONFIG}"], timeout=10)  # one left from before a restart holds the port
  proc = None
  next_prepare = 0.0
  while True:
    want = params.get_bool("SshEnabled")
    try:
      write_keys(keys_text(params.get("GithubSshKeys")))
    except OSError as e:
      log(f"keys file: {e}")
    running = proc is not None and proc.poll() is None
    if want and not running and time.monotonic() >= next_prepare:
      if prepare():
        out = open(LOG, "a")
        proc = subprocess.Popen(as_root([SSHD, "-D", "-e", "-f", CONFIG]), stdout=out, stderr=subprocess.STDOUT)
        out.close()
        log("ssh on (port 8022)")
        next_prepare = time.monotonic() + LOOP_S * 2  # a quick exit (port in use, ...) is retried a bit later
      else:
        next_prepare = time.monotonic() + INSTALL_RETRY_S
    elif not want and running:
      proc.terminate()
      try:
        proc.wait(5)
      except subprocess.TimeoutExpired:
        proc.kill()
      proc = None
      log("ssh off")
    time.sleep(LOOP_S)


if __name__ == "__main__":
  main()
