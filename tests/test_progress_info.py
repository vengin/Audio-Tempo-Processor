"""Progress bars show the remaining time, per file and overall, from the recently measured speeds:
a file: its remaining audio / its own recent speed; overall: once every file left runs and has its own
time, the longest file time, else all remaining audio / the recent speed of all files (at least the
longest file time)."""
import re
import time

import pytest

import tempo


@pytest.mark.parametrize("seconds, text", [
  (0, "0:00"), (5.4, "0:05"), (75, "1:15"), (3599.6, "1:00:00"), (3725, "1:02:05"), (-3, "0:00"),
])
def test_format_eta(seconds, text):
  assert tempo.format_eta(seconds) == text


def test_time_left_text():
  assert tempo.time_left_text(75) == "1:15"
  assert tempo.time_left_text(74.2) == "1:15"  # Rounded up
  assert tempo.time_left_text(3725) == "1:02:05"
  assert tempo.time_left_text(None) == ""  # Unknown
  assert tempo.time_left_text(0) == ""     # Nothing left
  assert tempo.time_left_text(0.001) == "0:01"  # Not '0:00'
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


@pytest.fixture
def timing(env, monkeypatch):
  """The app with its settings taken (remaining time on), an overall bar and times shown at every call."""
  app = env.app
  app.settings = app.snapshot_settings()
  assert app.settings.show_remaining_time
  app.total_progress = tempo.CustomProgressBar(env.root, width=600, height=20)
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
  return app


def running(app, *files, waiting=()):
  """Sets the running files: (name, output duration, converted so far, recent speed, seconds since
  ffmpeg reported it); returns their bars."""
  bars = {}
  now = time.monotonic()
  for name, dst_time, processed, rate, age in files:
    bars[name] = tempo.CustomProgressBar(app.master, width=600, height=20)
    app.running_files[name] = {"bar": bars[name], "dst_time": dst_time, "processed": processed, "rate": rate,
                               "reported": now - age}
    app.processed_seconds_arr[name] = processed
  app.pending_files.update({f"wait{i}": d for i, d in enumerate(waiting)})
  return bars


def test_file_time_is_its_remaining_audio_over_its_speed(timing):
  bars = running(timing, ("a", 1000, 400, 100, 0.0), ("b", 1000, 900, 50, 0.0), ("c", 1000, 100, 0, 0.0))
  timing.update_time_left(run_finished=False)
  assert bars["a"].info_var.get() == "0:06"  # 600 s of audio at 100 s/s
  assert bars["b"].info_var.get() == "0:02"
  assert bars["c"].info_var.get() == ""  # Speed not measured yet


def test_file_time_counts_down_between_ffmpeg_reports(timing):
  # ffmpeg reports about every 0.5 s: the time since its last report is already gone
  bars = running(timing, ("a", 1000, 400, 100, 2.5))
  timing.update_time_left(run_finished=False)
  assert bars["a"].info_var.get() == "0:04"  # 6 s - 2.5 s, rounded up


def test_file_shows_at_least_one_second_until_it_is_finished(timing):
  # At 100% (or past its estimate) a file still being finished by ffmpeg shows 0:01, not nothing
  bars = running(timing, ("done", 1000, 1000, 100, 0.0), ("late", 1000, 900, 100, 5.0))
  timing.update_time_left(run_finished=False)
  assert bars["done"].info_var.get() == "0:01"
  assert bars["late"].info_var.get() == "0:01"
  bars["done"].set_progress(100)  # A full bar keeps it
  assert bars["done"].info_var.get() == "0:01"


def test_overall_time_without_waiting_files_is_the_longest_file_time(timing):
  running(timing, ("a", 1000, 400, 100, 0.0), ("b", 1000, 100, 100, 0.0))
  timing.total_meter = tempo.RateMeter(min_span=0)
  timing.total_meter.add(time.monotonic() - 5, 0)  # All files together: 100 s/s (would give 0:15)
  timing.update_time_left(run_finished=False)
  assert timing.total_progress.info_var.get() == "0:09"  # b: 900 s at 100 s/s


def test_overall_time_with_waiting_files_uses_the_speed_of_all_files(timing):
  running(timing, ("a", 1000, 500, 100, 0.0), waiting=[1950])
  timing.total_meter = tempo.RateMeter(min_span=0)
  timing.total_meter.add(time.monotonic() - 5, 0)  # 500 s converted in 5 s: 100 s/s
  timing.update_time_left(run_finished=False)
  assert timing.total_progress.info_var.get() == "0:25"  # (500 + 1950) s at 100 s/s


def test_overall_time_with_waiting_files_is_at_least_the_longest_file_time(timing):
  running(timing, ("a", 10000, 500, 100, 0.0), waiting=[100])
  timing.total_meter = tempo.RateMeter(min_span=0)
  timing.total_meter.add(time.monotonic() - 1, 0)  # 500 s/s together: 21 s
  timing.update_time_left(run_finished=False)
  assert timing.total_progress.info_var.get() == "1:35"  # a alone needs 95 s


def all_files_speed(app, rate):
  """The speed of all files together, measured over the last 5 s (the app adds the latest sample)."""
  app.total_meter = tempo.RateMeter(min_span=0)
  app.total_meter.add(time.monotonic() - 5, sum(app.processed_seconds_arr.values()) - 5 * rate)


def test_overall_time_counts_a_file_that_has_no_time_yet(timing):
  # b just started (no speed of its own yet): the overall is not just a's time
  running(timing, ("a", 1000, 900, 100, 0.0), ("b", 1000, 0, 0, 0.0))
  all_files_speed(timing, 120)
  timing.update_time_left(run_finished=False)
  assert timing.total_progress.info_var.get() == "0:10"  # (100 + 1000) s at 120 s/s, not a's 0:01


def test_overall_time_is_shown_while_the_last_file_has_no_time_yet(timing):
  # The last file started less than 3 s ago, the other files are finished
  bars = running(timing, ("last", 1000, 300, 0, 0.0))
  all_files_speed(timing, 150)
  timing.update_time_left(run_finished=False)
  assert bars["last"].info_var.get() == ""
  assert timing.total_progress.info_var.get() == "0:05"  # 700 s at 150 s/s


def test_overall_time_is_shown_between_two_files(timing):
  # 1 thread: the previous file finished, the next one is not running yet
  running(timing, waiting=[1000])
  all_files_speed(timing, 120)
  timing.update_time_left(run_finished=False)
  assert timing.total_progress.info_var.get() == "0:09"  # 1000 s at 120 s/s


def test_shown_times_change_once_per_interval(timing, monkeypatch):
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 60.0)
  bars = running(timing, ("a", 1000, 400, 100, 0.0))
  timing.update_time_left(run_finished=False)
  assert bars["a"].info_var.get() == "0:06"
  timing.running_files["a"]["processed"] = 700
  timing.update_time_left(run_finished=False)
  assert bars["a"].info_var.get() == "0:06"  # Not yet
  timing.update_time_left(run_finished=True)  # The end of the run is shown at once
  assert bars["a"].info_var.get() == "" and timing.total_progress.info_var.get() == ""


def test_overall_time_stays_between_its_updates(timing, monkeypatch):
  # The overall bar's '40%  0/1' text changes more often than its remaining time: it must not clear it
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 60.0)
  running(timing, ("a", 1000, 400, 100, 0.0))
  timing.total_dst_seconds, timing.total_files = 1000, 1
  timing.update_total_progress(force=True)
  assert timing.total_progress.info_var.get() == "0:06"
  timing.running_files["a"]["processed"] = timing.processed_seconds_arr["a"] = 500
  timing.update_total_progress(force=True)  # Within the interval: the text is updated, the time kept
  assert timing.total_progress.filename_var.get() == "50%  0/1"
  assert timing.total_progress.info_var.get() == "0:06"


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
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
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
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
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


def test_a_file_counts_as_waiting_until_it_is_running(make_app, monkeypatch):
  """A starting file stays waiting until it runs (its audio always counts in the overall time);
  a file that does not run (skipped when processed) is no longer waiting."""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
  env = make_app({"n_threads": 1})
  for name in ("a_late.m4a", "b.mp3", "c.mp3"):
    env.audio(name, duration=80000, steps=4, step_delay=0.1)
  app = env.app
  original_scan = app.queue_audio_files

  def queue_audio_files():
    original_scan()
    (env.dst / "a_late.mp3").write_text("late", encoding="utf-8")  # Appears after the scan: skipped
  monkeypatch.setattr(app, "queue_audio_files", queue_audio_files)
  starting = {}
  original_monitor = tempo.AudioProcessor.monitor_progress

  def monitor_progress(self, process, progress_bar, dst_time, relative_path):
    starting[relative_path] = sorted(self.pending_files)  # ffmpeg started, progress not yet monitored
    return original_monitor(self, process, progress_bar, dst_time, relative_path)
  monkeypatch.setattr(tempo.AudioProcessor, "monitor_progress", monitor_progress)
  both = []
  original_update = app.update_time_left

  def update_time_left(run_finished):
    both.extend(set(app.running_files) & set(app.pending_files))
    original_update(run_finished)
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  env.run()
  assert starting == {"b.mp3": ["b.mp3", "c.mp3"], "c.mp3": ["c.mp3"]}
  assert both == []  # Never waiting and running at once
  assert app.pending_files == {} and app.running_files == {}


def test_overall_time_equals_last_file_time(make_app, monkeypatch):
  """Once every file left runs and has its own time, the overall time is exactly the largest of them."""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
  env = make_app({"n_threads": 2})
  env.audio("long.mp3", duration=400000, steps=12, step_delay=0.2)
  env.audio("short.mp3", duration=100000, steps=4, step_delay=0.2)
  app = env.app
  checked = []
  original = app.update_time_left

  def update_time_left(run_finished):
    original(run_finished)
    files = [bar.info_var.get() for bar in app.progress_bars if bar.info_var.get()]
    if not app.pending_files and files and len(files) == len(app.running_files):
      checked.append((app.total_progress.info_var.get(), files))
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  env.run()
  assert checked
  for total, files in checked:
    assert total == max(files, key=lambda text: [int(x) for x in text.split(":")]), checked


def test_next_file_starts_at_zero_percent(make_app, monkeypatch):
  """A bar's next file starts at 0% with no remaining time from the previous file, even while
  ffmpeg is still starting up (no progress line yet); a full bar shows at most 0:01."""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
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
  assert not [(p, i) for p, i in seen_full(seen) if i not in ("", "0:01")], seen


def seen_full(seen):
  """(progress, info) of the full bars in seen."""
  return [(progress, info) for _, progress, info in seen if progress >= 100]


def test_remaining_time_stays_until_the_file_is_finished(make_app, monkeypatch):
  """After its last progress report ffmpeg still needs 1.5 s (the fake's hang), longer than estimated:
  the bar keeps 0:01 until the file is finished, then the time is removed. (The fake's last report
  only arrives when it exits, so the bar is not yet full meanwhile; for a full bar see
  test_file_shows_at_least_one_second_until_it_is_finished.)"""
  monkeypatch.setattr(tempo, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(tempo, "TIME_LEFT_INTERVAL", 0.0)
  seen = []
  original = tempo.AudioProcessor.process_gui_queue

  def process_gui_queue(self):
    original(self)
    if self.progress_bars:
      bar = self.progress_bars[0]
      seen.append((time.monotonic(), bar.progress_var.get(), bar.info_var.get()))
  monkeypatch.setattr(tempo.AudioProcessor, "process_gui_queue", process_gui_queue)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  env.audio("a.mp3", duration=80000, steps=4, step_delay=0.2, hang=1.5)
  env.run()
  infos = [info for _, _, info in seen]
  assert "0:01" in infos and infos[-1] == "", infos  # Finished: removed
  last = len(infos) - 1 - infos[::-1].index("0:01")  # The final 0:01 run, up to the end of the file
  first = last
  while first > 0 and infos[first - 1] == "0:01":
    first -= 1
  assert seen[last][0] - seen[first][0] >= 1.0, seen  # Kept during (most of) the 1.5 s
  assert set(infos[last + 1:]) == {""}  # Not shown again
