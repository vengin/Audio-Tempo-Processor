"""A missing configured ffmpeg falls back to an ffmpeg (with ffprobe next to it) found on PATH."""
import os

import tempo
from conftest import read_output

PLACEHOLDER = b"placeholder for the tempo.py test-suite - never executed\n"


def only_on_path(monkeypatch, tmp_path, directory):
  """PATH holds only `directory`; the current directory (searched first on Windows) holds no ffmpeg."""
  monkeypatch.setenv("PATH", str(directory))
  monkeypatch.chdir(tmp_path)


def test_ffprobe_path_for_keeps_the_extension():
  assert tempo.ffprobe_path_for(os.path.join("C:\\tools", "ffmpeg.exe")) == os.path.join("C:\\tools", "ffprobe.exe")
  assert tempo.ffprobe_path_for(os.path.join("/usr/bin", "ffmpeg")) == os.path.join("/usr/bin", "ffprobe")


def test_missing_ffmpeg_uses_the_one_on_path(make_app, monkeypatch, tmp_path):
  missing = str(tmp_path / "nowhere" / "ffmpeg.exe")
  env = make_app({"ffmpeg_path": missing})
  only_on_path(monkeypatch, tmp_path, os.path.dirname(env.fake_ffmpeg))
  env.audio("a.mp3", duration=4)
  env.run()
  assert os.path.normcase(env.app.ffmpeg_path.get()) == os.path.normcase(env.fake_ffmpeg)
  assert read_output(env.dst / "a.mp3")["complete"]
  assert "1 Files Total: 1 Processed" in env.status()
  assert f"FFMPEG not found at: {missing}; using {env.app.ffmpeg_path.get()} (found on PATH)" in env.status()
  assert not env.dialogs
  env.app.save_config()  # The found path is remembered
  assert os.path.normcase(env.fake_ffmpeg) in os.path.normcase(env.cfg_path.read_text())


def test_empty_ffmpeg_path_uses_the_one_on_path(make_app, monkeypatch, tmp_path):
  env = make_app({"ffmpeg_path": ""})
  only_on_path(monkeypatch, tmp_path, os.path.dirname(env.fake_ffmpeg))
  assert env.app.check_executables() == (True, "")
  assert os.path.normcase(env.app.ffmpeg_path.get()) == os.path.normcase(env.fake_ffmpeg)


def test_existing_ffmpeg_is_kept(make_app, monkeypatch, tmp_path):
  other = tmp_path / "other"
  other.mkdir()
  for name in ("ffmpeg.exe", "ffprobe.exe"):
    (other / name).write_bytes(PLACEHOLDER)  # Never launched: the configured ffmpeg exists
  env = make_app()
  only_on_path(monkeypatch, tmp_path, other)
  env.audio("a.mp3", duration=4)
  env.run()
  assert env.app.ffmpeg_path.get() == env.fake_ffmpeg
  assert "found on PATH" not in env.status()


def test_no_ffmpeg_anywhere_shows_an_error(make_app, monkeypatch, tmp_path):
  empty = tmp_path / "empty"
  empty.mkdir()
  env = make_app({"ffmpeg_path": str(tmp_path / "nowhere" / "ffmpeg.exe")})
  only_on_path(monkeypatch, tmp_path, empty)
  env.app.start_processing()
  assert [d[0] for d in env.dialogs] == ["showerror"]
  assert "on PATH" in env.dialogs[0][1][1]
  assert str(env.app.run_button.cget("state")) == "normal"


def test_ffmpeg_on_path_without_ffprobe_is_not_used(make_app, monkeypatch, tmp_path):
  lonely = tmp_path / "lonely"
  lonely.mkdir()
  (lonely / "ffmpeg.exe").write_bytes(PLACEHOLDER)
  missing = str(tmp_path / "nowhere" / "ffmpeg.exe")
  env = make_app({"ffmpeg_path": missing})
  only_on_path(monkeypatch, tmp_path, lonely)
  ok, msg = env.app.check_executables()
  assert not ok and "on PATH" in msg
  assert env.app.ffmpeg_path.get() == missing
