"""Progress bars show the remaining time, per file and overall, from a simulation of the rest of the run."""
import re

import pytest

import tempo


@pytest.mark.parametrize("seconds, text", [
  (0, "0:00"), (5.4, "0:05"), (75, "1:15"), (3599.6, "1:00:00"), (3725, "1:02:05"), (-3, "0:00"),
])
def test_format_eta(seconds, text):
  assert tempo.format_eta(seconds) == text


def test_time_left_text():
  assert tempo.time_left_text(75) == "1:15"
  assert tempo.time_left_text(3725) == "1:02:05"
  assert tempo.time_left_text(None) == ""  # Unknown
  assert tempo.time_left_text(0) == ""     # Nothing left
  assert tempo.time_left_text(0.4) == ""   # Not '0:00'
  assert tempo.time_left_text(0.6) == "0:01"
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


def learned(model, n, speed, t0=0.0):
  """Lets model measure `speed` per file with n files running (from t0 for 10 s)."""
  model.add(t0, n, 0)
  model.add(t0 + 10, n, n * speed * 10)


def test_speed_model_learns_per_number_of_files():
  model = tempo.SpeedModel()
  assert model.speed(4) is None  # Nothing measured yet
  learned(model, 6, 70)
  assert model.speed(6) == pytest.approx(70)
  assert model.speed(12) == pytest.approx(35)  # More files: the total speed is shared
  assert model.speed(5) == pytest.approx(84)  # Fewer files: same total speed (420) ...
  assert model.speed(1) == pytest.approx(70 * 6 ** 0.5)  # ... but one file at most sqrt(6) times faster
  learned(model, 2, 172, t0=100)  # Measured later in the run: used from now on
  assert model.speed(2) == pytest.approx(172)
  assert model.speed(1) == pytest.approx(172 * 2 ** 0.5)
  assert model.speed(6) == pytest.approx(70)


def test_speed_model_averages_until_a_speed_is_learned():
  # Fast PC: the number of running files changes every 2 s, before SPEED_MIN_SPAN (5 s) at any n.
  # Each file converts 100 audio s/s: the average speed is used (an ETA is shown).
  model = tempo.SpeedModel()
  model.add(0.0, 0, 0)
  model.add(0.0, 4, 0)
  assert model.speed(4) is None
  total = 0
  for t, n in ((2, 4), (4, 3), (6, 2)):  # n files ran for the 2 s before t; now one fewer runs
    total += n * 100 * 2
    model.add(t, n - 1, total)
    if t < tempo.RATE_MIN_SPAN:
      assert model.speed(n - 1) is None  # Measured for too short
  assert not model.speed_by_n  # Nothing learned at any n ...
  assert model.speed(3) == pytest.approx(100)  # ... the average over 4, 3 and 2 files (mean n 3)
  assert model.speed(6) == pytest.approx(50)  # Other n: same rule as for a learned speed
  assert model.speed(1) == pytest.approx(100 * 3 ** 0.5)
  model.add(16, 1, total + 220 * 10)  # 1 file for 10 s: a speed is learned and replaces the average
  assert model.speed(1) == pytest.approx(220)


def test_simulation_speeds_up_files_when_others_finish():
  speed = {2: 100, 1: 150}.get
  finish, total = tempo.simulate_finish_times({"a": (1000, 1.0), "b": (500, 1.0)}, [], speed)
  # Both at 100/s until b finishes (5 s); then a alone at 150/s: 500 left -> 3.33 s
  assert finish["b"] == pytest.approx(5)
  assert finish["a"] == pytest.approx(5 + 500 / 150)
  assert total == pytest.approx(finish["a"])


def test_simulation_starts_pending_files_and_uses_file_factors():
  speed = lambda n: 100.0
  finish, total = tempo.simulate_finish_times({"a": (1000, 2.0), "b": (100, 1.0)}, [300, 50], speed)
  assert finish["a"] == pytest.approx(5)    # 200/s
  assert finish["b"] == pytest.approx(1)
  # Pending files take b's place: 300 (1..4 s), then 50 (4..4.5 s)
  assert set(finish) == {"a", "b"} and total == pytest.approx(5)
  finish, total = tempo.simulate_finish_times({"b": (100, 1.0)}, [300, 600], speed)
  assert finish == {"b": pytest.approx(1)} and total == pytest.approx(10)


def test_shown_time_counts_down_steadily(env):
  app = env.app
  assert app.steady_time_left("a", 100.0, now=0.0) == 100.0
  assert app.steady_time_left("a", 98.5, now=1.0) == 99.0   # Close to 100 - 1: keep counting down
  assert app.steady_time_left("a", 98.9, now=2.0) == 98.0   # Never ticks up by a little
  assert app.steady_time_left("a", 80.0, now=3.0) == 80.0   # Real change: follow at once
  assert app.steady_time_left("a", None, now=4.0) is None   # Unknown: nothing shown
  assert app.steady_time_left("b", 3.0, now=0.0) == 3.0
  assert app.steady_time_left("b", 0.0, now=1.0) == 0.0     # Converted (100%): no stale 0:02 countdown


def record_info(monkeypatch):
  """Records every set_info(info) call as (progress bar, info)."""
  calls = []
  original = tempo.CustomProgressBar.set_info

  def set_info(self, info):
    calls.append((self, info))
    original(self, info)
  monkeypatch.setattr(tempo.CustomProgressBar, "set_info", set_info)
  return calls


LEFT = re.compile(r"^\d+:\d\d(:\d\d)?$")


def test_file_bar_shows_time_left_then_clears(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "SPEED_MIN_SPAN", 0.0)
  env.audio("a.mp3", duration=80000, steps=4, step_delay=0.2, speed="N/A")  # Long audio: time left > 0
  env.run()
  bar = env.app.progress_bars[0]
  infos = [info for b, info in calls if b is bar]
  shown = [info for info in infos if info]
  assert shown and all(LEFT.match(info) for info in shown), shown
  assert infos[-1] == ""  # File finished: remaining time removed
  assert bar.info_var.get() == "" and env.app.running_files == {}


def test_overall_bar_shows_time_left_then_clears(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "SPEED_MIN_SPAN", 0.0)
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


def test_overall_time_equals_last_file_time(make_app, monkeypatch):
  """With no file waiting, the overall time is exactly the largest time of the running files."""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "SPEED_MIN_SPAN", 0.0)
  env = make_app({"n_threads": 2})
  env.audio("long.mp3", duration=400000, steps=12, step_delay=0.2)
  env.audio("short.mp3", duration=100000, steps=4, step_delay=0.2)
  app = env.app
  checked = []
  original = app.update_time_left

  def update_time_left(run_finished):
    original(run_finished)
    files = [bar.info_var.get() for bar in app.progress_bars if bar.info_var.get()]
    if not app.pending_files and files:
      checked.append((app.total_progress.info_var.get(), files))
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  env.run()
  assert checked
  for total, files in checked:
    assert total == max(files, key=lambda text: [int(x) for x in text.split(":")]), checked


def test_next_file_starts_at_zero_percent(make_app, monkeypatch):
  """A bar's next file starts at 0% with no remaining time from the previous file, even while
  ffmpeg is still starting up (no progress line yet); a full bar never shows a remaining time."""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "SPEED_MIN_SPAN", 0.0)
  seen = []  # (filename, progress, info) of bar 1 after each GUI update: what the user sees
  original = tempo.AudioProcessor.process_gui_queue

  def process_gui_queue(self):
    original(self)
    if self.progress_bars:
      bar = self.progress_bars[0]
      seen.append((bar.filename_var.get(), bar.progress_var.get(), bar.info_var.get()))
  monkeypatch.setattr(tempo.AudioProcessor, "process_gui_queue", process_gui_queue)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  env.audio("a.mp3", duration=80000, steps=4, step_delay=0.2)
  env.audio("b.mp3", duration=80000, steps=4, step_delay=0.2, start_delay=1.0)  # Slow ffmpeg start-up
  env.run()
  b_seen = [(progress, info) for name, progress, info in seen if name == "b.mp3"]
  assert b_seen and b_seen[0][0] == 0, b_seen[:3]
  starting = b_seen[:next(i for i, (progress, _) in enumerate(b_seen) if progress > 0)]
  assert len(starting) > 3 and all(progress == 0 for progress, _ in starting)  # 0% during the start-up
  assert not [(p, i) for p, i in seen_full(seen) if i], seen


def seen_full(seen):
  """(progress, info) of the full bars in seen."""
  return [(progress, info) for _, progress, info in seen if progress >= 100]
