"""Cancel button: stops the run; finished outputs are kept, unfinished outputs and waiting files dropped."""
import tempfile
import time

import pytest

import tempo
from conftest import read_output

CHAPTERS = [[0, 20, "One"], [20, 40, "Two"]]


@pytest.fixture
def tmp_tempdir(tmp_path, monkeypatch):
  """Temporary chapter files go to an own directory, so leftovers can be checked."""
  d = tmp_path / "tmpdir"
  d.mkdir()
  monkeypatch.setattr(tempfile, "tempdir", str(d))
  return d


def cancel_when(env, condition, timeout=20.0):
  """Presses Cancel (as the button does) once condition() is true; returns the press time holder."""
  pressed = {}
  deadline = time.monotonic() + timeout

  def poll():
    if condition():
      pressed["at"] = time.monotonic()
      env.app.cancel_button.invoke()
    elif time.monotonic() < deadline:
      env.root.after(20, poll)
  env.root.after(20, poll)
  return pressed


def running(app, *names):
  with app.processed_seconds_arr_lock:
    return all(name in app.running_files for name in names)


def dst_files(env):
  return sorted(p.relative_to(env.dst).as_posix() for p in env.dst.rglob("*") if p.is_file())


def asked(env):
  return [d for d in env.dialogs if d[0] == "askyesno"]


def test_cancel_button_only_enabled_while_processing(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", steps=4, step_delay=0.1)
  app = env.app
  assert str(app.cancel_button["state"]) == "disabled"
  during = []
  env.root.after(100, lambda: during.append((str(app.cancel_button["state"]), str(app.run_button["state"]))))
  env.run()
  assert during == [("normal", "disabled")]
  assert str(app.cancel_button["state"]) == "disabled" and str(app.run_button["state"]) == "normal"


def test_cancel_stops_running_and_waiting_files(make_app, tmp_tempdir):
  env = make_app({"n_threads": 2, "tempo": 2.0})
  env.audio("a.mp3", steps=2, step_delay=0.05)  # Finishes before Cancel
  env.audio("b.mp3", steps=2, step_delay=0.05, hang=60, chapters=CHAPTERS, duration=40)
  env.audio("c.mp3", steps=2, step_delay=0.05, hang=60)
  env.audio("d.mp3")  # Waiting: never started
  env.audio("e.mp3")
  app = env.app
  partials = [env.dst / "b.mp3.part", env.dst / "c.mp3.part"]  # Must be deleted
  pressed = cancel_when(env, lambda: running(app, "b.mp3", "c.mp3") and all(f.exists() for f in partials))
  env.run(timeout=30)
  assert time.monotonic() - pressed["at"] < 10  # Killed, not waited for (hang=60)
  assert len(asked(env)) == 1  # Confirmed first
  assert dst_files(env) == ["a.mp3"]  # Unfinished .part outputs removed, waiting files not started
  assert read_output(env.dst / "a.mp3")["complete"]
  assert list(tmp_tempdir.iterdir()) == []  # Chapters file removed
  assert (app.successfully_converted_files, app.error_files, app.skipped_files) == (1, 0, 0)
  summary = env.status().strip().splitlines()[-1]
  assert summary.startswith("Cancelled. 5 Files Total: 1 Processed, 4 Cancelled"), summary
  assert "Error" not in env.status()  # Killed ffmpeg is not reported as a failure
  texts = sorted(bar.filename_var.get() for bar in app.progress_bars)
  assert texts == ["Cancelled: b.mp3", "Cancelled: c.mp3"]
  assert all(bar.info_var.get() == "" for bar in app.progress_bars)  # No remaining time left over
  assert app.total_progress.info_var.get() == ""
  assert app.total_progress.progress_var.get() < 100  # Not shown as complete
  assert str(app.run_button["state"]) == "normal" and str(app.cancel_button["state"]) == "disabled"
  assert not app.show_remaining_time_cb.instate(["disabled"])


def test_cancel_declined_continues_the_run(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", steps=4, step_delay=0.1)
  env.audio("b.mp3", steps=4, step_delay=0.1)
  app = env.app
  answers = []

  def decline(*args, **kwargs):
    answers.append(args)
    return False
  monkeypatch.setattr(tempo.messagebox, "askyesno", decline)
  cancel_when(env, lambda: running(app, "a.mp3"))
  env.run()
  assert len(answers) == 1
  assert app.successfully_converted_files == 2 and dst_files(env) == ["a.mp3", "b.mp3"]
  assert "Cancelled" not in env.status()


def test_cancel_during_the_scan_starts_nothing(make_app):
  env = make_app({"n_threads": 2})
  for name in ("a.mp3", "b.mp3", "c.mp3", "d.mp3"):
    env.audio(name, probe_delay=0.3)
  app = env.app
  cancel_when(env, lambda: app.scanning and app.total_files >= 1)
  env.run(timeout=30)
  assert app.threads == [] and app.progress_bars == []
  assert dst_files(env) == []
  assert env.status().strip().splitlines()[-1].startswith("Cancelled.")
  assert str(app.run_button["state"]) == "normal" and str(app.cancel_button["state"]) == "disabled"


def test_run_again_after_cancel(make_app):
  env = make_app({"n_threads": 1, "overwrite_option": "Skip existing files"})
  env.audio("a.mp3", steps=2, step_delay=0.05)
  env.audio("b.mp3", steps=2, step_delay=0.05, hang=60)
  env.audio("c.mp3", steps=2, step_delay=0.05)
  app = env.app
  cancel_when(env, lambda: running(app, "b.mp3"))
  env.run(timeout=30)
  assert dst_files(env) == ["a.mp3"]
  (env.src / "b.mp3").write_text('{"steps": 2, "step_delay": 0.05}', encoding="utf-8")  # No longer hangs
  env.run(timeout=30)  # Continues: the finished file is skipped, the others converted
  assert dst_files(env) == ["a.mp3", "b.mp3", "c.mp3"]
  assert (app.successfully_converted_files, app.skipped_files) == (2, 1)
  assert "Cancelled" not in env.status()


def test_cancel_when_every_file_started_is_not_shown_complete(make_app):
  """All files were started (none waiting): the overall bar still keeps the progress reached."""
  env = make_app({"n_threads": 2})
  env.audio("a.mp3", steps=2, step_delay=0.05, hang=60)
  env.audio("b.mp3", steps=2, step_delay=0.05, hang=60)
  app = env.app
  cancel_when(env, lambda: running(app, "a.mp3", "b.mp3"))
  env.run(timeout=30)
  total = app.total_progress
  assert total.progress_var.get() < 100 and not total.filename_var.get().startswith("100%"), total.filename_var.get()
