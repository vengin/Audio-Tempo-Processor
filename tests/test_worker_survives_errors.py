"""A per-file error (failed ffprobe, unexpected exception) must never kill a worker thread: the
remaining files are still converted and the error is counted exactly once."""
import pytest

from conftest import read_output


def assert_converted(env, *names):
  for name in names:
    out = env.dst / name
    assert out.exists(), f"{name} not converted; status:\n{env.status()}"
    assert read_output(out).get("complete"), name


def test_probe_failure_does_not_stop_remaining_files(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a_bad.mp3", probe_fail=True)
  env.audio("b.mp3")
  env.audio("c.mp3")

  env.run()

  assert env.app.file_info["a_bad.mp3"]["errored"] is True
  assert_converted(env, "b.mp3", "c.mp3")
  assert not (env.dst / "a_bad.mp3").exists()
  status = env.status()
  assert "3 Files Total: 2 Processed" in status, status
  assert "1 Errors" in status, status
  assert env.app.error_files == 1
  assert env.app.queue.unfinished_tasks == 0


def test_unexpected_exception_does_not_stop_remaining_files(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3")
  env.audio("b_boom.mp3")
  env.audio("c.mp3")
  original = env.app.generate_ffmpeg_command

  def generate(src_file_path, dst_file_path, *rest):
    if "b_boom" in src_file_path:
      raise RuntimeError("boom")
    return original(src_file_path, dst_file_path, *rest)

  monkeypatch.setattr(env.app, "generate_ffmpeg_command", generate)

  env.run()

  assert_converted(env, "a.mp3", "c.mp3")
  status = env.status()
  assert "Error processing b_boom.mp3: boom" in status, status
  assert "3 Files Total: 2 Processed" in status, status
  assert "1 Errors" in status, status
  assert env.app.error_files == 1
  assert env.app.queue.unfinished_tasks == 0
  assert all(not t.is_alive() for t in env.app.threads)
