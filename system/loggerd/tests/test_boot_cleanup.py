import threading

from openpilot.system.loggerd import deleter
from openpilot.system.loggerd.boot_cleanup import clear_recording_locks

OLD, NEW = "00000001--0123456789--3", "00000002--0123456789--0"


def make(tmp_path):
  root, shm = tmp_path / "realdata", tmp_path / "shm"
  shm.mkdir()
  for name in (OLD, NEW, "boot"):
    (root / name).mkdir(parents=True)
    (root / name / "rlog.zst").write_bytes(b"1")
  for name in ("rlog.lock", "fcamera.hevc.lock"):
    (root / OLD / name).touch()
  (root / "boot" / "other.lock").touch()
  (root / "note.lock").touch()
  return root, shm


def test_only_the_marks_go(tmp_path):
  root, shm = make(tmp_path)
  assert clear_recording_locks(str(root), str(shm)) == 2
  assert [p.name for p in (root / OLD).iterdir()] == ["rlog.zst"]
  assert (root / "boot" / "other.lock").exists() and (root / "note.lock").exists() and (root / NEW / "rlog.zst").exists()


def test_once_after_a_start_of_the_device(tmp_path):
  root, shm = make(tmp_path)
  clear_recording_locks(str(root), str(shm))
  (root / NEW / "rlog.lock").touch()  # being written now
  assert clear_recording_locks(str(root), str(shm)) == 0 and (root / NEW / "rlog.lock").exists()


def test_what_is_elsewhere_stays(tmp_path):
  root, shm = make(tmp_path)
  card = tmp_path / "sd"
  card.mkdir()
  (card / "rlog.lock").touch()
  (root / "00000003--0123456789--0").symlink_to(card)
  clear_recording_locks(str(root), str(shm))
  assert (card / "rlog.lock").exists()


def test_no_recordings_and_no_shared_memory(tmp_path):
  (tmp_path / "shm").mkdir()
  assert clear_recording_locks(str(tmp_path / "none"), str(tmp_path / "shm")) == 0
  (tmp_path / "b").mkdir()
  root, _ = make(tmp_path / "b")
  assert clear_recording_locks(str(root), str(tmp_path / "no")) == 0


def test_the_oldest_drive_is_deleted_again(tmp_path, monkeypatch):
  def first_deleted(root):
    stop, gone = threading.Event(), []
    monkeypatch.setattr(deleter.Paths, "log_root", staticmethod(lambda: str(root)))
    monkeypatch.setattr(deleter, "sd_log_root", lambda: None)
    monkeypatch.setattr(deleter, "get_available_percent", lambda default: 1)
    monkeypatch.setattr(deleter, "listdir_by_creation", lambda d: [OLD, NEW])
    monkeypatch.setattr(deleter, "get_preserved_segments", lambda dirs: set())
    monkeypatch.setattr(deleter.shutil, "rmtree", lambda p: (gone.append(p.rsplit("/", 1)[1]), stop.set()))
    deleter.deleter_thread(stop)
    return gone[0]
  root, shm = make(tmp_path)
  assert first_deleted(root) == NEW  # the newer one goes while the mark is there
  clear_recording_locks(str(root), str(shm))
  assert first_deleted(root) == OLD
