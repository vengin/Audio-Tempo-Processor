"""The source scan (one ffprobe per file) runs in a background thread: the GUI keeps processing
events during a long scan (it used to be 'Not Responding'), the Run button is disabled as soon as
processing starts, and closing the window during the scan stops it without starting any worker."""
import os
import threading
import time
import tkinter as tk

import tempo
from conftest import read_output

N_FILES = 5
PROBE_DELAY = 0.3  # Scan takes >= N_FILES * PROBE_DELAY (plus one interpreter start per probe)


def count_probes(app, monkeypatch):
  """Counts finished get_metadata_info() calls (from any thread)."""
  probes = {"n": 0}
  lock = threading.Lock()
  original = app.get_metadata_info

  def spy(*args, **kwargs):
    try:
      return original(*args, **kwargs)
    finally:
      with lock:
        probes["n"] += 1

  monkeypatch.setattr(app, "get_metadata_info", spy)
  return probes


def count_ffmpeg_launches(monkeypatch):
  launched = []
  original = tempo.subprocess.Popen

  class SpyPopen(original):
    def __init__(self, args, *a, **kw):
      if os.path.basename(str(args[0])).lower() == "ffmpeg.exe":
        launched.append(args)
      super().__init__(args, *a, **kw)

  monkeypatch.setattr(tempo.subprocess, "Popen", SpyPopen)
  return launched


def test_gui_stays_responsive_during_scan(make_app, monkeypatch):
  env = make_app({"n_threads": 2})
  names = [f"{c}_file.mp3" for c in "abcde"[:N_FILES]]
  for name in names:
    env.audio(name, probe_delay=PROBE_DELAY)
  app = env.app
  probes = count_probes(app, monkeypatch)
  beats = []  # (time, probes finished, Run button state)

  def heartbeat():
    beats.append((time.monotonic(), probes["n"], str(app.run_button["state"])))
    if not app.processing_complete:
      env.root.after(50, heartbeat)

  env.root.after(0, heartbeat)  # Scheduled before env.run()'s start_processing() callback
  env.run(timeout=60)

  assert len(beats) >= 2, beats
  gaps = [b[0] - a[0] for a, b in zip(beats, beats[1:])]
  scan_beats = [b for b in beats if 0 < b[1] < N_FILES]
  assert scan_beats, f"no event processed while scanning; max gap {max(gaps):.2f}s"
  assert max(gaps) < 0.5, f"GUI blocked for {max(gaps):.2f}s (scan >= {N_FILES * PROBE_DELAY}s)"
  assert all(b[2] == tk.DISABLED for b in scan_beats), scan_beats
  # Results are unchanged
  status = env.status()
  assert app.successfully_converted_files == N_FILES, status
  assert f"{N_FILES} Files Total: {N_FILES} Processed" in status, status
  assert f"{N_FILES} files analyzed" in status, status
  for name in names:
    assert read_output(env.dst / name)["complete"], name
  assert str(app.run_button["state"]) == tk.NORMAL
  assert app.total_progress.filename_var.get() == f"100%  {N_FILES}/{N_FILES}"


def test_closing_during_scan_stops_it_and_starts_no_worker(make_app, monkeypatch):
  env = make_app()
  for c in "abcde"[:N_FILES]:
    env.audio(f"{c}_file.mp3", probe_delay=PROBE_DELAY)
  app = env.app
  probes = count_probes(app, monkeypatch)
  launched = count_ffmpeg_launches(monkeypatch)
  state = {"closed": False, "probes_at_close": None, "deadline": time.monotonic() + 30}

  def close_during_scan():
    if 0 < probes["n"] < N_FILES and not app.threads:
      state["probes_at_close"] = probes["n"]
      app.on_closing()  # Destroys the root: mainloop() returns
      state["closed"] = True
      return
    if time.monotonic() > state["deadline"] or app.processing_complete:
      env.root.quit()
      return
    env.root.after(20, close_during_scan)

  env.root.after(0, app.start_processing)
  env.root.after(20, close_during_scan)
  env.root.mainloop()

  assert state["closed"], "on_closing() could not run during the scan (GUI blocked)"
  scan_thread = getattr(app, "scan_thread", None)
  assert scan_thread is not None and not scan_thread.is_alive(), "scan did not stop"
  time.sleep(2 * PROBE_DELAY)
  assert probes["n"] <= state["probes_at_close"] + 1, probes  # At most the probe in flight
  assert app.threads == [] and launched == [], launched
  assert not any(t.name.startswith("Worker-") and t.is_alive() for t in threading.enumerate())
  assert list(env.dst.iterdir()) == []


def test_total_duration_is_of_the_original_files(make_app, monkeypatch):
  """The scan summary shows the length of the source files, not of the outputs (divided by the tempo)."""
  monkeypatch.setattr(tempo, "UPDATE_STATUS_TIMEOUT", 0)  # Also post the line shown during the scan, per file
  env = make_app({"tempo": 2.0})
  env.audio("a_file.mp3", duration=5400)
  env.audio("b_file.mp3", duration=1800)
  app = env.app
  messages = []
  original = app.post_status

  def spy(message, *args, **kwargs):
    messages.append(message)
    original(message, *args, **kwargs)

  monkeypatch.setattr(app, "post_status", spy)
  env.run()

  assert [m for m in messages if "files analyzed" in m] == [
    "1 files analyzed, total duration: 1.50 Hours",
    "2 files analyzed, total duration: 2.00 Hours",
    "2 files analyzed, total duration: 2.00 Hours",  # Final summary
  ]
  # The total progress still counts output seconds
  assert app.total_dst_seconds == 3600
  assert app.total_progress.filename_var.get() == "100%  2/2"
