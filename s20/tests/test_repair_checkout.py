"""
s20/repair_checkout.py: committed text files that a power loss filled with 0 bytes (same size, so git still sees them
as unchanged) or left empty are put back, in the checkout and in its submodules. Binary files, git-lfs files (pointer
in git, real file in the checkout), files committed empty and patched submodule files stay as they are.
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "repair_checkout.py")
LFS = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 4096\n"


def git(repo, *args):
  subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "protocol.file.allow=always",
                  *args], check=True, capture_output=True)


def write(path, data):
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with open(path, "wb") as f:
    f.write(data)


def read(path):
  with open(path, "rb") as f:
    return f.read()


def zero_fill(path):
  """What the power loss left: same size and modification time, all 0 bytes."""
  st = os.stat(path)
  with open(path, "r+b") as f:
    f.write(b"\0" * st.st_size)
  os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


class TestRepairCheckout(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    t = self.tmp.name
    self.sub_src = os.path.join(t, "sub_src")
    write(os.path.join(self.sub_src, "board", "main.c"), b"int main(void) { return 0; }\n")
    write(os.path.join(self.sub_src, "SConscript"), b"Import('env')\n")
    git(self.sub_src, "init", "-q")
    git(self.sub_src, "add", ".")
    git(self.sub_src, "commit", "-qm", "sub")

    self.repo = os.path.join(t, "repo")
    self.files = {
      "SConstruct": b"import os\nprint('build')\n" * 20,
      "selfdrive/a.py": b"x = 1\n",
      "run.sh": b"#!/bin/bash\necho run\n",
      "empty.txt": b"",
      "model.bin": bytes(range(256)) * 4,
      "models/big.onnx": LFS,
    }
    for name, data in self.files.items():
      write(os.path.join(self.repo, name), data)
    git(self.repo, "init", "-q")
    git(self.repo, "add", ".")
    git(self.repo, "submodule", "add", "-q", self.sub_src, "panda")
    git(self.repo, "commit", "-qm", "main")
    git(self.repo, "status")  # git's index holds the files' sizes and times, as after a checkout
    # the lfs file as the checkout holds it: the real (binary) file, not the pointer
    write(os.path.join(self.repo, "models/big.onnx"), b"\0\1\2\3" * 1024)
    # an S20 patch in the submodule (s20/apply_patches.sh): a changed file, no 0 bytes
    write(os.path.join(self.repo, "panda", "board", "main.c"), b"int main(void) { return 1; }\n")

  def tearDown(self):
    self.tmp.cleanup()

  def run_repair(self):
    return subprocess.run([sys.executable, SCRIPT, self.repo], capture_output=True, text=True, check=False)

  def test_clean_checkout_untouched(self):
    r = self.run_repair()
    self.assertEqual(r.returncode, 0, r.stdout)
    self.assertEqual(r.stdout, "")
    self.assertEqual(read(os.path.join(self.repo, "panda", "board", "main.c")), b"int main(void) { return 1; }\n")

  def test_zero_filled_files_put_back(self):
    for name in ("SConstruct", "selfdrive/a.py"):
      zero_fill(os.path.join(self.repo, name))
    write(os.path.join(self.repo, "run.sh"), b"")  # left empty
    zero_fill(os.path.join(self.repo, "panda", "SConscript"))
    r = self.run_repair()
    self.assertEqual(r.returncode, 3, r.stdout)
    for name in ("SConstruct", "selfdrive/a.py", "run.sh"):
      self.assertEqual(read(os.path.join(self.repo, name)), self.files[name], name)
      self.assertIn(f"put back {name}", r.stdout)
    self.assertEqual(read(os.path.join(self.repo, "panda", "SConscript")), b"Import('env')\n")
    self.assertIn("put back panda/SConscript", r.stdout)
    # binary, lfs, empty and the patched file: as they were
    self.assertEqual(read(os.path.join(self.repo, "model.bin")), self.files["model.bin"])
    self.assertEqual(read(os.path.join(self.repo, "models/big.onnx")), b"\0\1\2\3" * 1024)
    self.assertEqual(read(os.path.join(self.repo, "empty.txt")), b"")
    self.assertEqual(read(os.path.join(self.repo, "panda", "board", "main.c")), b"int main(void) { return 1; }\n")
    # and again: nothing left
    self.assertEqual(self.run_repair().returncode, 0)

  def test_zero_filled_binary_not_touched(self):
    # a binary file with 0 bytes is not told apart from its content: left as it is (not text)
    zero_fill(os.path.join(self.repo, "model.bin"))
    self.assertEqual(self.run_repair().returncode, 0)

  def test_broken_index_made_again(self):
    # power lost while submodules.sh wrote the submodules: their git index all 0 bytes ("index file corrupt", every git
    # command there fails), and a file in it too; the checkout's own index the same
    sub_index = os.path.join(self.repo, ".git", "modules", "panda", "index")
    zero_fill(sub_index)
    zero_fill(os.path.join(self.repo, "panda", "SConscript"))
    zero_fill(os.path.join(self.repo, ".git", "index"))
    zero_fill(os.path.join(self.repo, "selfdrive/a.py"))
    r = self.run_repair()
    self.assertEqual(r.returncode, 3, r.stdout)
    self.assertIn("git index of . was broken", r.stdout)
    self.assertIn("git index of panda was broken", r.stdout)
    self.assertIn("put back panda/SConscript", r.stdout)
    self.assertIn("put back selfdrive/a.py", r.stdout)
    self.assertEqual(read(os.path.join(self.repo, "panda", "SConscript")), b"Import('env')\n")
    self.assertEqual(read(os.path.join(self.repo, "selfdrive/a.py")), self.files["selfdrive/a.py"])
    # the patched file and the lfs file stay as they are; git works again
    self.assertEqual(read(os.path.join(self.repo, "panda", "board", "main.c")), b"int main(void) { return 1; }\n")
    self.assertEqual(read(os.path.join(self.repo, "models/big.onnx")), b"\0\1\2\3" * 1024)
    git(os.path.join(self.repo, "panda"), "status")
    git(self.repo, "submodule", "status")
    self.assertEqual(self.run_repair().returncode, 0)

  def test_lock_left_behind_removed(self):
    # a git stopped half way (power lost, or killed by a restart): its index.lock blocks every later git command there
    write(os.path.join(self.repo, ".git", "modules", "panda", "index.lock"), b"\0" * 64)
    zero_fill(os.path.join(self.repo, "panda", "SConscript"))
    r = self.run_repair()
    self.assertEqual(r.returncode, 3, r.stdout)
    self.assertIn("index.lock (left by a git that stopped half way)", r.stdout)
    self.assertEqual(read(os.path.join(self.repo, "panda", "SConscript")), b"Import('env')\n")
    self.assertFalse(os.path.exists(os.path.join(self.repo, ".git", "modules", "panda", "index.lock")))

  def test_gone_file_put_back(self):
    # an earlier repair removed it and its checkout failed (a git lock): written again; a gone lfs file is not
    os.remove(os.path.join(self.repo, "panda", "SConscript"))
    os.remove(os.path.join(self.repo, "model.bin"))
    os.remove(os.path.join(self.repo, "models/big.onnx"))
    r = self.run_repair()
    self.assertEqual(r.returncode, 3, r.stdout)
    self.assertEqual(read(os.path.join(self.repo, "panda", "SConscript")), b"Import('env')\n")
    self.assertEqual(read(os.path.join(self.repo, "model.bin")), self.files["model.bin"])
    self.assertFalse(os.path.exists(os.path.join(self.repo, "models/big.onnx")))

  def test_partly_zeroed_file(self):
    path = os.path.join(self.repo, "SConstruct")
    data = bytearray(read(path))
    data[100:300] = b"\0" * 200
    write(path, bytes(data))
    self.assertEqual(self.run_repair().returncode, 3)
    self.assertEqual(read(path), self.files["SConstruct"])


if __name__ == "__main__":
  unittest.main()
