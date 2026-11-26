"""Source scan picks files by extension (AUD_EXT): every entry must be a real '.ext' suffix."""
import os

import tempo
from conftest import read_output


def queued_paths(app):
  """Relative paths queued for processing by the last scan."""
  return sorted(rel for _, rel in list(app.queue.queue))


def test_aud_ext_entries_start_with_dot():
  assert [ext for ext in tempo.AUD_EXT if not ext.startswith(".")] == []


def test_aud_ext_has_no_duplicates():
  assert sorted({ext for ext in tempo.AUD_EXT if tempo.AUD_EXT.count(ext) > 1}) == []


def test_scan_picks_up_supported_extensions_only(env):
  supported = [".mp3", ".m4a", ".m4b", ".wav", ".ogg", ".flac", ".ac3"]
  expected = []
  for i, ext in enumerate(supported):
    env.audio(f"f{i}{ext}")
    expected.append(f"f{i}{ext}")
  env.audio("upper.M4B")
  expected.append("upper.M4B")
  # Names merely ending in the letters of an extension are not audio files.
  for name in ("c.am4b", "dm4b", "xwav", "notes.txt"):
    env.audio(name)

  env.app.settings = env.app.snapshot_settings()  # Normally taken by start_processing()
  env.app.queue_audio_files()

  assert queued_paths(env.app) == sorted(expected)
  assert env.app.total_files == len(expected)


def test_run_converts_m4b_and_wav_but_ignores_lookalike_names(env):
  env.audio("a.m4b", duration=4)
  env.audio("b.wav", duration=6)
  env.audio("c.am4b", duration=4)
  env.audio("dm4b", duration=4)

  env.run()

  out_a = env.dst / "a.mp3"
  out_b = env.dst / "b.mp3"
  assert out_a.exists() and out_b.exists()
  assert os.path.normcase(read_output(out_a)["input"]) == os.path.normcase(str(env.src / "a.m4b"))
  assert os.path.normcase(read_output(out_b)["input"]) == os.path.normcase(str(env.src / "b.wav"))
  assert sorted(os.listdir(env.dst)) == ["a.mp3", "b.mp3"]
  assert "2 Files Total: 2 Processed" in env.status()
