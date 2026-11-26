"""Two sources mapping to the same output (song.mp3 + song.flac -> song.mp3) must not both be
converted into that file: destinations are resolved at scan time, and a source colliding with an
output already claimed in this run is reported as an error (Skip/Overwrite) or gets the next
free '(i)' name (Rename) - also when two worker threads would otherwise race for the same name."""
import os
import threading

from conftest import read_output


def assert_counts(env, processed, skipped, errors):
  app = env.app
  status = env.status()
  assert app.files_completed_attempt == app.total_files, status
  assert app.successfully_converted_files == processed, status
  assert app.skipped_files == skipped, status
  assert app.error_files == errors, status


def spy_ffmpeg_commands(env, monkeypatch, barrier=None):
  """Records (src, dst) of every ffmpeg command; optionally makes the workers meet at a barrier
  before launching ffmpeg (so both have chosen their destination before either output exists)."""
  calls = []
  original = env.app.generate_ffmpeg_command

  def generate(src, dst, *rest):
    calls.append((os.path.basename(str(src)), os.path.basename(str(dst))))
    if barrier is not None:
      try:
        barrier.wait()
      except threading.BrokenBarrierError:
        pass
    return original(src, dst, *rest)

  monkeypatch.setattr(env.app, "generate_ffmpeg_command", generate)
  return calls


def check_single_conversion(env, calls):
  status = env.status()
  assert len(calls) == 1, (calls, status)
  winner = calls[0][0]
  loser = ({"song.mp3", "song.flac"} - {winner}).pop()
  assert calls[0][1] == "song.mp3", calls
  out = read_output(env.dst / "song.mp3")
  assert out["complete"], status
  assert os.path.basename(out["input"]) == winner, out
  # The colliding source is reported as an error naming the other source
  assert any(loser in line and winner in line and "Error" in line for line in status.splitlines()), status
  assert_counts(env, processed=1, skipped=0, errors=1)
  assert "2 Files Total: 1 Processed, 1 Errors" in status, status


def test_collision_with_skip_converts_only_one(make_app, monkeypatch):
  env = make_app({"overwrite_option": "Skip existing files"})
  env.audio("song.mp3", step_delay=0.05)
  env.audio("song.flac", step_delay=0.05)
  calls = spy_ffmpeg_commands(env, monkeypatch)

  env.run()

  check_single_conversion(env, calls)


def test_collision_with_overwrite_converts_only_one(make_app, monkeypatch):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  env.audio("song.mp3", step_delay=0.05)
  env.audio("song.flac", step_delay=0.05)
  (env.dst / "song.mp3").write_text("old", encoding="utf-8")
  calls = spy_ffmpeg_commands(env, monkeypatch)

  env.run()

  check_single_conversion(env, calls)


def test_rename_collision_picks_distinct_names(make_app, monkeypatch):
  env = make_app({"overwrite_option": "Rename existing files", "n_threads": 2})
  env.audio("song.mp3")
  env.audio("song.m4a")
  (env.dst / "song.mp3").write_text("existing", encoding="utf-8")
  calls = spy_ffmpeg_commands(env, monkeypatch, barrier=threading.Barrier(2, timeout=5))

  env.run()

  status = env.status()
  assert (env.dst / "song.mp3").read_text(encoding="utf-8") == "existing", status
  assert sorted(dst for _, dst in calls) == ["song(1).mp3", "song(2).mp3"], (calls, status)
  inputs = set()
  for name in ("song(1).mp3", "song(2).mp3"):
    out = read_output(env.dst / name)
    assert out["complete"], status
    inputs.add(os.path.basename(out["input"]))
  assert inputs == {"song.mp3", "song.m4a"}, status
  assert_counts(env, processed=2, skipped=0, errors=0)
