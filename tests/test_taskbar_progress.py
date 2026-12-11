"""Overall progress on the taskbar button: green while processing, red after failures or Cancel,
cleared (and the button flashed) after a successful run. Apps in tests use FakeTaskbar (conftest)."""
import sys

import pytest
import tkinter as tk

import tempo
from conftest import FakeTaskbar
from test_cancel import cancel_when, running

RealTaskbar = tempo.TaskbarProgress  # Before the autouse fixture replaces it with FakeTaskbar
NOPROGRESS, NORMAL, ERROR, PAUSED = 0, 2, 4, 8


def values(taskbar):
  return [v for kind, v in taskbar.shown if kind == "value"]


def states(taskbar):
  return [v for kind, v in taskbar.shown if kind == "state"]


def test_successful_run_shows_progress_then_clears_and_flashes(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", duration=4, steps=4, step_delay=0.1)
  env.audio("b.mp3", duration=4, steps=4, step_delay=0.1)
  env.run()
  taskbar = env.app.taskbar
  assert states(taskbar) == [NORMAL, NOPROGRESS]
  shown = values(taskbar)
  assert shown[0] == 0 and shown[-1] == 100 and shown == sorted(shown)
  assert len(shown) > 2  # Progress in between, not only start and end
  assert taskbar.flashes == 1


def test_failed_file_leaves_the_bar_red_at_100(make_app):
  env = make_app()
  env.audio("good.mp3", duration=4)
  env.audio("bad.mp3", duration=4, exit_code=1)
  env.run()
  taskbar = env.app.taskbar
  assert (taskbar.state, taskbar.value) == (ERROR, 100)
  assert taskbar.flashes == 0


def test_cancel_leaves_the_bar_red_at_the_progress_reached(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", steps=2, step_delay=0.05)
  env.audio("b.mp3", steps=2, step_delay=0.05, hang=60)
  app = env.app
  cancel_when(env, lambda: running(app, "b.mp3"))
  env.run(timeout=30)
  assert app.taskbar.state == ERROR and app.taskbar.value < 100
  assert app.taskbar.flashes == 0


def test_next_run_starts_green_again(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  f = env.audio("a.mp3", duration=4, exit_code=1)
  env.run()
  assert env.app.taskbar.state == ERROR
  f.write_text('{"duration": 4}', encoding="utf-8")
  del env.app.taskbar.shown[:]
  env.run()
  assert env.app.taskbar.shown[:2] == [("state", NORMAL), ("value", 0)]
  assert env.app.taskbar.state == NOPROGRESS


def test_no_taskbar_progress_before_a_run(make_app):
  env = make_app()
  env.pump()
  assert env.app.taskbar.shown == [] and env.app.taskbar.flashes == 0


# State logic of TaskbarProgress (no app needed)

def test_progress_after_the_run_ended_is_ignored():
  taskbar = FakeTaskbar(None)
  taskbar.set_value(50)  # No run yet
  taskbar.start()
  taskbar.set_value(40.6)
  taskbar.set_value(40.6)  # Unchanged: not sent again
  taskbar.clear()
  taskbar.set_value(100)  # Late update after the end
  assert taskbar.shown == [("state", NORMAL), ("value", 0), ("value", 41), ("state", NOPROGRESS)]


def test_pause_turns_a_running_bar_yellow_and_back():
  taskbar = FakeTaskbar(None)
  taskbar.set_paused(True)  # No run: nothing shown
  taskbar.start()
  taskbar.set_value(30)
  taskbar.set_paused(True)
  taskbar.set_paused(True)
  taskbar.set_value(35)  # Value still updated, stays yellow
  taskbar.set_paused(False)
  taskbar.error()
  taskbar.set_paused(True)  # Red stays red
  assert taskbar.shown == [("state", NORMAL), ("value", 0), ("value", 30), ("state", PAUSED),
                           ("value", 35), ("state", NORMAL), ("state", ERROR)]


def test_values_are_clamped_to_percent():
  taskbar = FakeTaskbar(None)
  taskbar.start()
  taskbar.set_value(250)
  taskbar.set_value(-3)
  assert values(taskbar) == [0, 100, 0]


# The real Windows implementation

def test_real_taskbar_is_a_no_op_off_windows(monkeypatch):
  monkeypatch.setattr(sys, "platform", "linux")
  taskbar = RealTaskbar(None)  # Never touches the window off Windows
  for call in (taskbar.start, lambda: taskbar.set_value(50), lambda: taskbar.set_paused(True),
               taskbar.error, taskbar.clear, taskbar.flash):
    call()
  assert taskbar._com() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows taskbar")
def test_real_taskbar_calls_windows_without_errors():
  root = tk.Tk()
  try:
    root.withdraw()
    root.update_idletasks()
    taskbar = RealTaskbar(root)
    assert taskbar._com() is not None  # ITaskbarList3 created
    taskbar.start()
    taskbar.set_value(50)
    taskbar.set_paused(True)
    taskbar.set_paused(False)
    taskbar.error()
    taskbar.clear()
    taskbar.flash()
    assert taskbar.state == NOPROGRESS
  finally:
    root.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows taskbar")
def test_real_taskbar_survives_a_destroyed_window():
  root = tk.Tk()
  root.withdraw()
  taskbar = RealTaskbar(root)
  root.destroy()
  taskbar.start()  # The window is gone: nothing happens, no exception
  taskbar.flash()
