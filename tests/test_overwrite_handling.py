"""handle_overwrite(): 'Rename existing files' must look for free names with the .mp3 output
extension (not the source extension), and an output that appeared after the scan with
'Skip existing files' (or an unknown option) is a skip, not an error."""
import os

from conftest import read_output


def assert_counts(env, processed, skipped, errors):
  app = env.app
  status = env.status()
  assert app.files_completed_attempt == app.total_files, status
  assert app.successfully_converted_files == processed, status
  assert app.skipped_files == skipped, status
  assert app.error_files == errors, status


def test_rename_uses_mp3_output_extension(make_app):
  env = make_app({"overwrite_option": "Rename existing files"})
  env.audio("a.m4a")
  (env.dst / "a.mp3").write_text("original", encoding="utf-8")
  (env.dst / "a(1).mp3").write_text("first rename", encoding="utf-8")

  env.run()

  status = env.status()
  assert (env.dst / "a.mp3").read_text(encoding="utf-8") == "original", status
  assert (env.dst / "a(1).mp3").read_text(encoding="utf-8") == "first rename", status
  out = read_output(env.dst / "a(2).mp3")
  assert out["complete"], status
  assert not (env.dst / "a(1).m4a").exists()
  assert "Renaming: a.m4a to a(2).mp3" in status, status
  assert_counts(env, processed=1, skipped=0, errors=0)


def test_rename_in_subfolder_uses_mp3_output_extension(make_app):
  env = make_app({"overwrite_option": "Rename existing files"})
  env.audio("sub/b.flac")
  (env.dst / "sub").mkdir()
  (env.dst / "sub" / "b.mp3").write_text("original", encoding="utf-8")
  (env.dst / "sub" / "b(1).mp3").write_text("first rename", encoding="utf-8")

  env.run()

  assert (env.dst / "sub" / "b(1).mp3").read_text(encoding="utf-8") == "first rename"
  assert read_output(env.dst / "sub" / "b(2).mp3")["complete"], env.status()
  assert_counts(env, processed=1, skipped=0, errors=0)


def create_outputs_after_scan(env, monkeypatch, names):
  """Wraps queue_audio_files() so the given outputs appear after the scan, before processing."""
  original = env.app.queue_audio_files

  def queue_audio_files():
    original()
    for name in names:
      (env.dst / name).write_text("late", encoding="utf-8")

  monkeypatch.setattr(env.app, "queue_audio_files", queue_audio_files)


def test_output_created_after_scan_is_skipped(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  env.audio("a_late.m4a")
  env.audio("b_ok.mp3")
  create_outputs_after_scan(env, monkeypatch, ["a_late.mp3"])

  env.run()

  status = env.status()
  assert (env.dst / "a_late.mp3").read_text(encoding="utf-8") == "late", status
  assert read_output(env.dst / "b_ok.mp3")["complete"], status
  assert "Error" not in status, status
  assert "Skipping: a_late.m4a" in status, status
  assert_counts(env, processed=1, skipped=1, errors=0)
  assert "2 Files Total: 1 Processed, 1 Skipped" in status, status


def test_unknown_overwrite_option_behaves_like_skip(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3")
  env.audio("b.mp3")
  (env.dst / "a.mp3").write_text("existing", encoding="utf-8")
  env.app.overwrite_options.set("Bogus option")

  env.run()

  status = env.status()
  assert (env.dst / "a.mp3").read_text(encoding="utf-8") == "existing", status
  assert read_output(env.dst / "b.mp3")["complete"], status
  assert "Error" not in status, status
  assert_counts(env, processed=1, skipped=1, errors=0)
