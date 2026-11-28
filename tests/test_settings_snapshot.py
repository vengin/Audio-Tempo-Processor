"""Processing settings are snapshotted when a run starts: worker threads never read Tk variables
(not thread-safe), and changing a field while a run is in progress (or during the scan) does not
change the tempo, destination, compression or ffmpeg path of the remaining files."""
import os
import threading
import tkinter as tk

from conftest import read_output

SETTINGS_VARS = ("ffmpeg_path", "tempo", "src_dir", "dst_dir", "n_threads", "overwrite_options",
                 "preset_var", "process_current_folder_var", "preserve_timestamps")


def spy_variable_gets(env, monkeypatch):
  """Records (setting name, thread name) of settings-variable reads made from non-main threads.
  (Progress bar variables are not settings; their thread-safety is a separate fix.)"""
  names = {str(getattr(env.app, n)): n for n in SETTINGS_VARS}
  calls = []
  for cls in (tk.Variable, tk.StringVar, tk.IntVar, tk.DoubleVar, tk.BooleanVar):
    original = cls.__dict__.get("get")
    if original is None:
      continue

    def get(self, _original=original):
      if threading.current_thread() is not threading.main_thread() and str(self) in names:
        calls.append((names[str(self)], threading.current_thread().name))
      return _original(self)

    monkeypatch.setattr(cls, "get", get)
  return calls


def test_workers_do_not_read_tk_variables(make_app, monkeypatch):
  env = make_app({"preset": "Preset2: Compressed", "preserve_timestamps": "True"})
  for name in ("a_1.mp3", "b_2.mp3", "c_3.flac", "d_4.mp3"):
    env.audio(name)
  calls = spy_variable_gets(env, monkeypatch)

  env.run()

  assert env.app.successfully_converted_files == 4, env.status()
  assert calls == [], sorted(set(calls))


def test_changes_during_run_do_not_affect_remaining_files(make_app, tmp_path):
  env = make_app({"n_threads": 1, "preset": "Preset1: High quality"})
  names = ("a_1.mp3", "b_2.mp3", "c_3.mp3")
  for name in names:
    env.audio(name, steps=3, step_delay=0.05)
  other_dst = tmp_path / "other_dst"
  other_dst.mkdir()
  app = env.app
  changed = {}

  def change():
    if not app.active_processes:  # First conversion not started yet
      env.root.after(10, change)
      return
    changed["pending"] = app.queue.qsize()  # Files not started yet when the fields change
    app.tempo.set(1.0)
    app.dst_dir.set(str(other_dst))
    app.overwrite_options.set("Overwrite existing files")
    app.preset_var.set("Preset2: Compressed")
    app.preserve_timestamps.set(False)
    app.ffmpeg_path.set(str(tmp_path / "missing" / "ffmpeg.exe"))

  env.root.after(10, change)
  env.run()

  status = env.status()
  assert changed.get("pending", 0) >= 1, (changed, status)
  assert app.successfully_converted_files == 3, status
  assert list(other_dst.iterdir()) == [], status
  for name in names:
    out = read_output(env.dst / (os.path.splitext(name)[0] + ".mp3"))
    assert out["complete"], (name, status)
    assert out["tempo"] == 2.0, (name, out)
    assert "-ar" not in out["args"], (name, out["args"])  # Preset1: no resampling


def test_changes_during_scan_do_not_affect_remaining_files(make_app, monkeypatch, tmp_path):
  env = make_app()
  names = ("a_1.mp3", "b_2.mp3", "c_3.mp3")
  for name in names:
    env.audio(name, duration=4.0)
  other_dst = tmp_path / "other_dst"
  other_dst.mkdir()
  app = env.app
  original = app.get_metadata_info

  def probe(*args, **kwargs):
    result = original(*args, **kwargs)
    # The user edits the fields while the scan is still running
    app.tempo.set(1.0)
    app.dst_dir.set(str(other_dst))
    app.preset_var.set("Preset2: Compressed")
    return result

  monkeypatch.setattr(app, "get_metadata_info", probe)
  env.run()

  status = env.status()
  assert app.successfully_converted_files == 3, status
  assert list(other_dst.iterdir()) == [], status
  for name in names:
    assert app.file_info[name]["duration"] == 2.0, (name, app.file_info[name])
    out = read_output(env.dst / name)
    assert out["tempo"] == 2.0, (name, out)
    assert "-ar" not in out["args"], (name, out["args"])  # Preset1: no resampling
