"""Each progress bar shows its own file: quick files (skipped/errored) are not all taken by one worker."""
import pytest

import tempo


def bar_texts(app):
  return [bar.filename_var.get() for bar in app.progress_bars]


@pytest.mark.parametrize("attempt", range(3))  # Must not depend on thread timing
def test_skipped_and_errored_files_fill_all_bars(make_app, attempt):
  env = make_app({"n_threads": 16, "overwrite_option": "Skip existing files"})
  for name in ("a.mp3", "a1.mp3", "b.mp3", "c.mp3"):
    env.audio(name, duration=4)
    (env.dst / name).write_text("existing output")  # -> skipped
  env.audio("a2.mp3", probe_fail=True)  # -> error (no metadata)
  env.run()
  assert "5 Files Total: 0 Processed, 4 Skipped, 1 Errors" in env.status()
  # Files are queued in name order: a.mp3, a1.mp3, a2.mp3, b.mp3, c.mp3
  assert bar_texts(env.app) == ["Skipping: a.mp3", "Skipping: a1.mp3", "Error: a2.mp3",
                                "Skipping: b.mp3", "Skipping: c.mp3"]
  assert all(bar.progress_var.get() == 100 for bar in env.app.progress_bars)


def test_more_files_than_threads_all_processed(make_app):
  env = make_app({"n_threads": 2, "overwrite_option": "Skip existing files"})
  names = [f"f{i}.mp3" for i in range(7)]
  for name in names[:4]:
    env.audio(name, duration=4)
    (env.dst / name).write_text("existing output")
  for name in names[4:]:
    env.audio(name, duration=4)
  env.run()
  assert "7 Files Total: 3 Processed, 4 Skipped" in env.status()
  assert bar_texts(env.app)[0] != "" and bar_texts(env.app)[1] != ""
  assert env.app.queue.unfinished_tasks == 0  # task_done() exactly once per queued file
