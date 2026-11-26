"""Conversion success is decided from ffmpeg's exit code after the process has exited (not from
poll() right after stderr EOF, when the process may still be running): every successful file is
counted as processed and gets its timestamp preserved; a non-zero exit code is an error."""
import gc
import os
import subprocess

import tempo
from conftest import read_output

OLD_MTIME = 1_000_000_000  # 2001-09-09


def test_all_successful_conversions_counted_and_timestamps_preserved(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  names = [f"{c}_file.mp3" for c in "abcdef"]
  for i, name in enumerate(names):
    os.utime(env.audio(name), (OLD_MTIME + i, OLD_MTIME + i))

  # Repeat the run (overwriting outputs) to make the poll()-before-exit race visible.
  # Each run destroys the previous run's progress widgets: keep the GC from finalising their Tk
  # Variables on a worker/status thread (Tk from a non-main thread); collect on the main thread.
  gc.collect()
  gc.disable()
  try:
    for run in range(3):
      env.run()

      status = env.status()
      assert "6 Files Total: 6 Processed" in status, f"run {run}:\n{status}"
      assert "Errors" not in status, f"run {run}:\n{status}"
      for name in names:
        out = env.dst / name
        assert read_output(out).get("complete"), name
        assert os.stat(out).st_mtime == os.stat(env.src / name).st_mtime, f"run {run}: {name}"
      gc.collect()
  finally:
    gc.enable()


class LateExitPopen(subprocess.Popen):
  """Simulates ffmpeg closing stderr before it has exited: poll() reports "still running" until
  wait() has reaped the process."""
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._reaped = False

  def poll(self):
    return self.returncode if self._reaped else None

  def wait(self, timeout=None):
    rc = super().wait(timeout)
    self._reaped = True
    return rc


def test_success_decided_after_process_exit(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  monkeypatch.setattr(tempo.subprocess, "Popen", LateExitPopen)
  for name in ("a.mp3", "b.mp3"):
    os.utime(env.audio(name), (OLD_MTIME, OLD_MTIME))

  env.run()

  status = env.status()
  assert "2 Files Total: 2 Processed" in status, status
  for name in ("a.mp3", "b.mp3"):
    assert os.stat(env.dst / name).st_mtime == OLD_MTIME, name


def test_nonzero_exit_code_counted_as_error(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a_fail.mp3", exit_code=1)
  env.audio("b_ok.mp3")

  env.run()

  status = env.status()
  assert "2 Files Total: 1 Processed, 1 Errors" in status, status
  assert env.app.error_files == 1
  assert env.app.successfully_converted_files == 1
  error_lines = [l for l in status.splitlines() if "a_fail.mp3" in l]
  assert error_lines, status
  assert "conversion failed with code 1" in " ".join(error_lines), status
  assert read_output(env.dst / "b_ok.mp3").get("complete")
