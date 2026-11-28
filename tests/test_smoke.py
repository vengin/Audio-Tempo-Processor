"""Baseline behaviour of the unmodified application (characterisation tests)."""
import os

from conftest import read_output


def test_app_loads_test_config(env):
  app = env.app
  assert app.ffmpeg_path.get() == env.fake_ffmpeg
  assert app.tempo.get() == 2.0
  assert app.n_threads.get() == 2
  assert app.src_dir.get() == str(env.src)


def test_fake_tools_probe_duration(env):
  f = env.audio("a.mp3", duration=7.5)
  seconds, ok, chapters, cover = env.app.get_metadata_info(env.fake_ffmpeg, str(f))
  assert ok and seconds == 7


def test_processes_files_end_to_end(env):
  env.audio("a.mp3", duration=4)
  env.audio("sub/b.flac", duration=6)
  env.run()
  out_a = env.dst / "a.mp3"
  out_b = env.dst / "sub" / "b.mp3"
  assert out_a.exists() and out_b.exists()
  doc = read_output(out_b)
  assert doc["complete"] and doc["tempo"] == 2.0
  assert os.path.normcase(doc["input"]) == os.path.normcase(str(env.src / "sub" / "b.flac"))
  assert "2 Files Total" in env.status()
