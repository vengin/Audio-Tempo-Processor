"""The remaining time on the progress bars can be switched off ("Show remaining time", on by default):
then nothing is calculated. The checkbox is locked while processing."""
import pytest
from tkinter import ttk

import tempo


@pytest.fixture(autouse=True)
def short_spans(monkeypatch):
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "SPEED_MIN_SPAN", 0.0)


def record_info(monkeypatch):
  calls = []
  original = tempo.CustomProgressBar.set_info

  def set_info(self, info):
    calls.append((self, info))
    original(self, info)
  monkeypatch.setattr(tempo.CustomProgressBar, "set_info", set_info)
  return calls


def checkbox(root, text):
  found = []
  def walk(w):
    for c in w.winfo_children():
      if isinstance(c, ttk.Checkbutton) and str(c.cget("text")) == text:
        found.append(c)
      walk(c)
  walk(root)
  return found


def test_on_by_default_with_a_checkbox(make_app):
  env = make_app(config=False)
  assert env.app.show_remaining_time_var.get() is True
  assert len(checkbox(env.root, "Show remaining time")) == 1


@pytest.mark.parametrize("value, shown", [("true", True), ("false", False)])
def test_setting_is_loaded_and_saved(make_app, value, shown):
  env = make_app({"show_remaining_time": value})
  assert env.app.show_remaining_time_var.get() is shown
  env.app.show_remaining_time_var.set(not shown)
  env.app.save_config()
  assert f"show_remaining_time = {str(not shown).lower()}" in env.cfg_path.read_text()


def run_long_files(env):
  for name in ("a.mp3", "b.mp3", "c.mp3"):
    env.audio(name, duration=80000, steps=6, step_delay=0.2)
  env.run()


def test_switched_off_shows_no_remaining_time(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 2, "show_remaining_time": "false"})
  run_long_files(env)
  assert [info for _, info in calls if info] == []
  assert "3 Files Total: 3 Processed" in env.status()


def test_switched_on_shows_remaining_time(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 2})
  run_long_files(env)
  assert any(info for b, info in calls if b is env.app.total_progress)
  assert any(info for b, info in calls if b in env.app.progress_bars)


def test_switched_off_calculates_nothing(make_app, monkeypatch):
  def fail(*args, **kwargs):
    raise AssertionError("remaining time calculated although switched off")
  for name in ("simulate_finish_times", "RateMeter"):
    monkeypatch.setattr(tempo, name, fail)
  monkeypatch.setattr(tempo.SpeedModel, "add", fail)
  env = make_app({"n_threads": 2, "show_remaining_time": "false"})
  run_long_files(env)
  assert "3 Files Total: 3 Processed" in env.status()
  assert env.app.pending_files == {}


def test_checkbox_locked_while_processing(make_app, monkeypatch):
  env = make_app({"n_threads": 2})
  app = env.app
  cb = checkbox(env.root, "Show remaining time")[0]
  assert not cb.instate(["disabled"])
  states = []
  original = app.update_time_left

  def update_time_left(run_finished):
    states.append(cb.instate(["disabled"]))
    original(run_finished)
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  run_long_files(env)
  assert states and all(states)
  assert not cb.instate(["disabled"])  # Unlocked when the run ends


def test_value_taken_when_the_run_starts(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 2})
  app = env.app
  original = app.update_time_left

  def update_time_left(run_finished):
    app.show_remaining_time_var.set(False)  # Even if changed (e.g. programmatically), this run keeps it on
    original(run_finished)
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  run_long_files(env)
  assert any(info for b, info in calls if b is app.total_progress)
