"""Progress bars show the processing speed and the remaining time (ETA), per file and overall."""
import pytest

import tempo


@pytest.mark.parametrize("seconds, text", [
  (0, "0:00"), (5.4, "0:05"), (75, "1:15"), (3599.6, "1:00:00"), (3725, "1:02:05"), (-3, "0:00"),
])
def test_format_eta(seconds, text):
  assert tempo.format_eta(seconds) == text


@pytest.mark.parametrize("speed, text", [(1.53, "1.5x"), (0.25, "0.2x"), (9.94, "9.9x"), (10, "10x"), (226.4, "226x")])
def test_format_speed(speed, text):
  assert tempo.format_speed(speed) == text


def test_progress_info():
  assert tempo.progress_info(2.0, 30) == "2.0x  ETA 0:15"
  assert tempo.progress_info(0, 30) == ""      # Speed unknown
  assert tempo.progress_info(None, 30) == ""
  assert tempo.progress_info(2.0, 0) == ""     # Nothing left
  assert tempo.progress_info(2.0, -1) == ""


def record_info(monkeypatch):
  """Records every set_info(info) call as (progress bar, info)."""
  calls = []
  original = tempo.CustomProgressBar.set_info

  def set_info(self, info):
    calls.append((self, info))
    original(self, info)
  monkeypatch.setattr(tempo.CustomProgressBar, "set_info", set_info)
  return calls


def test_file_bar_shows_ffmpeg_speed_and_eta(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  env.audio("a.mp3", duration=80, steps=4, speed="2.0x")  # 40 s output: 10 s done per step
  env.run()
  bar = env.app.progress_bars[0]
  infos = [info for b, info in calls if b is bar]
  # remaining 30 s at 2.0x -> 15 s; 20 s -> 10 s; 10 s -> 5 s
  assert "2.0x  ETA 0:15" in infos
  assert "2.0x  ETA 0:05" in infos
  assert infos[-1] == ""  # File finished: speed/ETA removed
  assert bar.info_var.get() == ""


def test_file_bar_measures_speed_if_ffmpeg_reports_none(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", duration=80, steps=4, speed="N/A")
  env.run()
  bar = env.app.progress_bars[0]
  infos = [info for b, info in calls if b is bar and info]
  assert infos and all("x  ETA " in info for info in infos)


def test_overall_bar_shows_speed_and_eta_then_clears(make_app, monkeypatch):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 2})
  for name in ("a.mp3", "b.mp3", "c.mp3"):
    env.audio(name, duration=80, steps=4, step_delay=0.1)
  env.run()
  total = env.app.total_progress
  infos = [info for b, info in calls if b is total]
  assert any("x  ETA " in info for info in infos)
  assert total.filename_var.get() == "100%  3/3"
  assert total.info_var.get() == ""  # Run finished: no ETA left over


def text_items(bar):
  """{text: (x, y, anchor, font)} of the bar's text items."""
  return {bar.itemcget(i, "text"): (*bar.coords(i), bar.itemcget(i, "anchor"), bar.itemcget(i, "font"))
          for i in bar.find_all() if bar.type(i) == "text"}


def test_info_is_right_aligned_and_does_not_move_the_name(env):
  bar = tempo.CustomProgressBar(env.root, width=600, height=20)
  bar.set_display_text("a.mp3")
  name_alone = text_items(bar)["a.mp3"]
  bar.set_info("2.0x  ETA 0:15")
  items = text_items(bar)
  assert set(items) == {"a.mp3", "2.0x  ETA 0:15"}
  assert items["a.mp3"] == name_alone  # Filename stays centered, unchanged
  assert name_alone[2] == "center"
  x, y, anchor, font = items["2.0x  ETA 0:15"]
  assert (x, anchor) == (bar.winfo_width() - 8, "e")  # Right edge, inside the bar
  assert font != name_alone[3]  # Own font
  bar.set_display_text("b.mp3")  # Next file: old speed/ETA must not stay
  assert bar.info_var.get() == "" and set(text_items(bar)) == {"b.mp3"}
