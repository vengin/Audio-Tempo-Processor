"""Progress bars show the remaining time, per file and overall, estimated from the recent processing rate."""
import re

import pytest

import tempo


@pytest.mark.parametrize("seconds, text", [
  (0, "0:00"), (5.4, "0:05"), (75, "1:15"), (3599.6, "1:00:00"), (3725, "1:02:05"), (-3, "0:00"),
])
def test_format_eta(seconds, text):
  assert tempo.format_eta(seconds) == text


def test_time_left_text():
  assert tempo.time_left_text(75) == "1:15 left"
  assert tempo.time_left_text(3725) == "1:02:05 left"
  assert tempo.time_left_text(None) == ""  # Unknown
  assert tempo.time_left_text(0) == ""     # Nothing left
  assert tempo.time_left_text(-1) == ""


def test_rate_meter_follows_recent_speed():
  meter = tempo.RateMeter(window=10, min_span=0)
  assert meter.rate() == 0 and meter.time_left(30) is None  # Not measurable yet
  meter.add(0, 0)
  meter.add(10, 10)  # 1 s/s
  assert meter.rate() == 1 and meter.time_left(30) == 30
  meter.add(11, 20)
  meter.add(12, 30)  # Now 10 s/s: within the window the rate is mixed
  assert meter.rate() == 30 / 12
  meter.add(25, 160)  # 10 s/s for 13 s: samples older than the window are dropped
  assert meter.rate() == 10 and meter.time_left(100) == 10
  meter.add(26, 160)  # Stalled: rate still from the window, not 0
  assert meter.rate() == 130 / 14


def test_rate_meter_needs_a_minimum_span():
  meter = tempo.RateMeter(window=10, min_span=3)
  meter.add(0, 0)
  meter.add(1, 100)  # Only 1 s measured (e.g. ffmpeg start-up): not used
  assert meter.rate() == 0 and meter.time_left(1000) is None
  meter.add(3, 600)
  assert meter.rate() == 200 and meter.time_left(1000) == 5


def test_overall_time_left_not_less_than_slowest_running_file(env, monkeypatch):
  app = env.app
  now = [100.0]
  monkeypatch.setattr(tempo.time, "monotonic", lambda: now[0])
  app.total_dst_seconds = 1000
  app.total_meter = tempo.RateMeter()
  app.total_meter.add(90, 0)  # 900 s of audio in the last 10 s: combined rate 90 s/s ...
  assert app.overall_time_left(900) == 100 / 90  # ... so the remaining 100 s need 1.1 s
  app.file_time_left = {"last.mp3": (99.0, 38.0)}  # But the last running file needed 38 s (1 s ago)
  assert app.overall_time_left(900) == 37.0
  app.file_time_left = {}
  app.total_meter = tempo.RateMeter()
  assert app.overall_time_left(0) is None  # Nothing measurable yet


def record_info(monkeypatch):
  """Records every set_info(info) call as (progress bar, info)."""
  calls = []
  original = tempo.CustomProgressBar.set_info

  def set_info(self, info):
    calls.append((self, info))
    original(self, info)
  monkeypatch.setattr(tempo.CustomProgressBar, "set_info", set_info)
  return calls


LEFT = re.compile(r"^\d+:\d\d(:\d\d)? left$")


def test_file_bar_shows_time_left_then_clears(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  env.audio("a.mp3", duration=80000, steps=4, step_delay=0.2, speed="N/A")  # Long audio: time left > 0
  env.run()
  bar = env.app.progress_bars[0]
  infos = [info for b, info in calls if b is bar]
  shown = [info for info in infos if info]
  assert shown and all(LEFT.match(info) for info in shown), shown
  assert infos[-1] == ""  # File finished: remaining time removed
  assert bar.info_var.get() == "" and env.app.file_time_left == {}


def test_overall_bar_shows_time_left_then_clears(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  env = make_app({"n_threads": 2})
  for name in ("a.mp3", "b.mp3", "c.mp3"):
    env.audio(name, duration=80000, steps=4, step_delay=0.2)
  env.run()
  total = env.app.total_progress
  shown = [info for b, info in calls if b is total and info]
  assert shown and all(LEFT.match(info) for info in shown), shown
  assert total.filename_var.get() == "100%  3/3"
  assert total.info_var.get() == ""  # Run finished: no remaining time left over


def text_items(bar):
  """{text: (x, y, anchor, font)} of the bar's text items."""
  return {bar.itemcget(i, "text"): (*bar.coords(i), bar.itemcget(i, "anchor"), bar.itemcget(i, "font"))
          for i in bar.find_all() if bar.type(i) == "text"}


def test_info_is_right_aligned_and_does_not_move_the_name(env):
  bar = tempo.CustomProgressBar(env.root, width=600, height=20)
  bar.set_display_text("a.mp3")
  name_alone = text_items(bar)["a.mp3"]
  bar.set_info("0:15 left")
  items = text_items(bar)
  assert set(items) == {"a.mp3", "0:15 left"}
  assert items["a.mp3"] == name_alone  # Filename stays centered, unchanged
  assert name_alone[2] == "center"
  x, y, anchor, font = items["0:15 left"]
  assert (x, anchor) == (bar.winfo_width() - 8, "e")  # Right edge, inside the bar
  assert font != name_alone[3]  # Own font
  bar.set_display_text("b.mp3")  # Next file: old remaining time must not stay
  assert bar.info_var.get() == "" and set(text_items(bar)) == {"b.mp3"}
