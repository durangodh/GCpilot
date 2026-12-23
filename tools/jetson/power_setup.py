"""Select NVIDIA's MAXN_SUPER mode and the full clocks, once per boot before inference (after the reference's)."""
import re
import subprocess
import sys
from pathlib import Path

CONFIG = Path('/etc/nvpmodel.conf')


def command(*args):
  # nvpmodel can ask to reboot; decline, never wait for terminal input
  return subprocess.run(args, input='NO\n', capture_output=True, text=True, timeout=20)


def mode_id(text, name='MAXN_SUPER'):
  text = '\n'.join(line.split('#', 1)[0] for line in text.splitlines())
  for header in re.findall(r'<\s*POWER_MODEL\s+([^>]+)>', text):
    fields = dict(re.findall(r'(ID|NAME)\s*=\s*([^\s>]+)', header))
    if fields.get('NAME') == name:
      return int(fields['ID'])
  return None


def selected():
  match = re.search(r'NV Power Mode:\s*([^\r\n]+)', command('/usr/sbin/nvpmodel', '-q').stdout)
  return match[1].strip() if match else None


def main():
  mode = mode_id(CONFIG.read_text())
  if mode is None:
    print('MAXN_SUPER is missing: update the Jetson to the Orin Nano Super firmware (JetPack 6.2 or newer)')
    return 1
  if selected() != 'MAXN_SUPER':
    out = command('/usr/sbin/nvpmodel', '-m', str(mode))
    print((out.stdout + out.stderr).strip())
  clocks = command('/usr/bin/jetson_clocks')
  print('power mode:', selected(), '/ jetson_clocks:', 'ok' if clocks.returncode == 0 else clocks.stderr.strip())
  return 0 if selected() == 'MAXN_SUPER' and clocks.returncode == 0 else 1


if __name__ == '__main__':
  sys.exit(main())
