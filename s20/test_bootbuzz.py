from s20 import bootbuzz


def test_failed():
  assert bootbuzz.failed(1, "")
  assert bootbuzz.failed(0, "Unknown command: synced")
  assert bootbuzz.failed(0, "Error: vibrator not found")
  assert not bootbuzz.failed(0, "")


def test_buzz_twice_falls_back(monkeypatch):
  calls = []

  def fake_cmds(ms):
    return [
      ("a", lambda: calls.append("a") or (255, "Unknown command")),
      ("b", lambda: calls.append("b") or (0, "")),
      ("c", lambda: calls.append("c") or (0, "")),
    ]

  monkeypatch.setattr(bootbuzz, "buzz_commands", fake_cmds)
  monkeypatch.setattr(bootbuzz, "log", lambda m: None)
  assert bootbuzz.buzz_twice(sleep=lambda s: None) == "b"
  assert calls == ["a", "b", "b"]


def test_once_per_boot(monkeypatch, tmp_path):
  done = tmp_path / "done"
  boot = tmp_path / "boot"
  marker = tmp_path / "marker"
  boot.write_text("id1\n")
  marker.write_text("1")
  monkeypatch.setattr(bootbuzz, "ROM_MARKER", str(marker))
  monkeypatch.setattr(bootbuzz, "BOOT_ID", str(boot))
  monkeypatch.setattr(bootbuzz, "DONE_FILE", str(done))
  monkeypatch.setattr(bootbuzz, "wait_boot_completed", lambda: True)
  n = []
  monkeypatch.setattr(bootbuzz, "buzz_twice", lambda: n.append(1) or "x")
  bootbuzz.main()
  bootbuzz.main()
  assert n == [1]
  boot.write_text("id2\n")
  bootbuzz.main()
  assert n == [1, 1]
