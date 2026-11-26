"""Each file is accounted for exactly once: files_completed_attempt ends at total_files and every
file is counted once as processed, skipped or errored (also when something fails after ffmpeg's
progress monitoring has already returned)."""
from conftest import read_output


def assert_counts(env, processed, skipped, errors):
  app = env.app
  status = env.status()
  assert app.files_completed_attempt == app.total_files, status
  assert app.successfully_converted_files == processed, status
  assert app.skipped_files == skipped, status
  assert app.error_files == errors, status
  assert processed + skipped + errors == app.total_files, status
  summary = f"{app.total_files} Files Total: {processed} Processed"
  if skipped:
    summary += f", {skipped} Skipped"
  if errors:
    summary += f", {errors} Errors"
  assert summary in status, status
  assert app.total_progress.filename_var.get() == f"100%  {app.total_files}/{app.total_files}"


def test_failure_after_monitoring_counted_once(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  for name in ("a.mp3", "b_boom.mp3", "c.mp3"):
    env.audio(name)
  original = env.app.monitor_progress
  original_finish = env.app.finish_processing
  finishers = []  # (files completed, successes) whenever finish_processing() is called

  def finish(*args, **kwargs):
    finishers.append((env.app.files_completed_attempt, env.app.successfully_converted_files))
    return original_finish(*args, **kwargs)

  monkeypatch.setattr(env.app, "finish_processing", finish)

  def monitor(process, progress_bar, dst_time, relative_path):
    rc = original(process, progress_bar, dst_time, relative_path)
    if "b_boom" in relative_path:
      raise RuntimeError("boom after monitoring")
    return rc

  monkeypatch.setattr(env.app, "monitor_progress", monitor)

  env.run()

  assert "Error processing b_boom.mp3: boom after monitoring" in env.status()
  assert_counts(env, processed=2, skipped=0, errors=1)
  # The summary is not produced before every file has been accounted for
  assert finishers and finishers[0] == (3, 2), finishers
  assert read_output(env.dst / "a.mp3").get("complete")
  assert read_output(env.dst / "c.mp3").get("complete")


def test_mixed_outcomes_counted_once(make_app):
  env = make_app({"n_threads": 2})
  env.audio("a_ok.mp3")
  env.audio("b_exists.mp3")
  (env.dst / "b_exists.mp3").write_text("existing", encoding="utf-8")
  env.audio("c_probe.mp3", probe_fail=True)
  env.audio("d_fail.mp3", exit_code=1)
  env.audio("e_ok.mp3")

  env.run()

  assert_counts(env, processed=2, skipped=1, errors=2)


def test_all_successful_counted_once(env):
  for name in ("a.mp3", "b.mp3", "c.mp3"):
    env.audio(name)

  env.run()

  assert_counts(env, processed=3, skipped=0, errors=0)


def test_all_skipped_counted_once(env):
  for name in ("a.mp3", "b.mp3"):
    env.audio(name)
    (env.dst / name).write_text("existing", encoding="utf-8")

  env.run()

  assert_counts(env, processed=0, skipped=2, errors=0)
