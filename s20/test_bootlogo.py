import os, subprocess, tempfile

from s20 import bootlogo


def _script(root: str) -> str:
  s = bootlogo.SCRIPT
  for p in ("/data/", "/product/", "/system/", "/system_ext/", "/oem/"):
    s = s.replace(" " + p, " $R" + p).replace("=" + p, "=$R" + p)
  return f"R={root}\n" + s


def _run(root: str) -> str:
  mod = os.path.join(root, "data/adb/modules/s20bootanim")
  with open(bootlogo.ANIM, "rb") as f:
    return subprocess.run(["sh", "-c", _script(root), "sh", mod], input=f.read(), capture_output=True, check=True).stdout.decode()


def test_no_magisk():
  root = tempfile.mkdtemp()
  assert "no Magisk" in _run(root)


def test_install_and_other_modules():
  root = tempfile.mkdtemp()
  for d in ("data/adb/modules/only_anim/system/product/media", "data/adb/modules/more/system/media", "data/local/tmp",
            "product/media"):
    os.makedirs(os.path.join(root, d))
  for f in ("product/media/bootanimation.zip", "data/adb/modules/only_anim/system/product/media/bootanimation.zip",
            "data/adb/modules/more/system/media/bootanimation.zip", "data/adb/modules/more/service.sh"):
    open(os.path.join(root, f), "w").write("x")
  out = _run(root)
  assert "installed" in out and "only_anim off" in out and "WARN: Magisk module more" in out
  with open(bootlogo.ANIM, "rb") as a, open(os.path.join(root, "data/adb/modules/s20bootanim/system/product/media/bootanimation.zip"), "rb") as b:
    assert a.read() == b.read()
  assert os.path.exists(os.path.join(root, "data/adb/modules/only_anim/disable"))
  assert not os.path.exists(os.path.join(root, "data/adb/modules/more/disable"))
  assert "up to date" in _run(root)
