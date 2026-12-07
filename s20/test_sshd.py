import os
import tempfile
import unittest

from s20 import sshd


class TestSshd(unittest.TestCase):
  def test_keys_text(self):
    text = sshd.keys_text(b"ssh-ed25519 AAAA me\n")
    lines = text.strip().split("\n")
    self.assertTrue(lines[0].startswith("ssh-rsa "))  # comma's setup key (APM)
    self.assertEqual(lines[-1], "ssh-ed25519 AAAA me")
    self.assertEqual(len(sshd.keys_text(None).strip().split("\n")), 1)

  def test_write_keys(self):
    with tempfile.TemporaryDirectory() as d:
      old, sshd.KEYS_FILE = sshd.KEYS_FILE, os.path.join(d, "keys")
      try:
        sshd.write_keys("a\n")
        sshd.write_keys("a\n")
        with open(sshd.KEYS_FILE) as f:
          self.assertEqual(f.read(), "a\n")
        self.assertEqual(os.stat(sshd.KEYS_FILE).st_mode & 0o777, 0o644)
      finally:
        sshd.KEYS_FILE = old

  def test_config_points_at_the_keys_file(self):
    with open(sshd.CONFIG) as f:
      conf = f.read()
    self.assertIn("Port 8022", conf)
    self.assertIn(f"AuthorizedKeysFile {sshd.KEYS_FILE}", conf)
    self.assertIn("PasswordAuthentication no", conf)


if __name__ == "__main__":
  unittest.main()
