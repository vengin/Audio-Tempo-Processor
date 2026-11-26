"""ffmpeg writes into a temporary '<name>.mp3.part' file in the destination folder; only a
successful conversion (exit code 0) is moved to the final name. A failed or killed conversion
leaves neither a partial final output nor the temporary file behind, so 'Skip existing files'
never mistakes a partial output for a finished one."""
import json
import os
import time

from conftest import read_output


def dst_files(env):
  return sorted(os.path.relpath(os.path.join(r, f), env.dst).replace(os.sep, "/")
                for r, _, files in os.walk(env.dst) for f in files)


def test_failed_conversion_leaves_nothing_and_is_retried(env):
  src = env.audio("a.mp3", exit_code=1)

  env.run()

  status = env.status()
  assert dst_files(env) == [], status
  assert env.app.error_files == 1, status

  # Fixed source, 'Skip existing files': the file must be converted now (not skipped)
  src.write_text(json.dumps({}), encoding="utf-8")
  env.run()

  status = env.status()
  assert dst_files(env) == ["a.mp3"], status
  assert read_output(env.dst / "a.mp3")["complete"], status
  assert env.app.successfully_converted_files == 1, status
  assert env.app.skipped_files == 0, status


def test_successful_conversion_leaves_only_final_output(env):
  src = env.audio("sub/a.m4a")
  old = time.time() - 10 * 24 * 3600
  os.utime(src, (old, old))

  env.run()

  status = env.status()
  assert dst_files(env) == ["sub/a.mp3"], status
  out = read_output(env.dst / "sub" / "a.mp3")
  assert out["complete"], status
  assert "-f" in out["args"] and out["args"][out["args"].index("-f") + 1] == "mp3", out["args"]
  assert abs(os.stat(env.dst / "sub" / "a.mp3").st_mtime - old) < 2, status
  assert env.app.successfully_converted_files == 1, status
  assert env.app.total_dst_sz == os.stat(env.dst / "sub" / "a.mp3").st_size


def test_overwrite_replaces_existing_output(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  env.audio("a.mp3")
  (env.dst / "a.mp3").write_text("old", encoding="utf-8")

  env.run()

  assert dst_files(env) == ["a.mp3"], env.status()
  assert read_output(env.dst / "a.mp3")["complete"], env.status()


def test_failed_overwrite_keeps_existing_output(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  env.audio("a.mp3", exit_code=1)
  (env.dst / "a.mp3").write_text("old", encoding="utf-8")

  env.run()

  assert dst_files(env) == ["a.mp3"], env.status()
  assert (env.dst / "a.mp3").read_text(encoding="utf-8") == "old"


def test_running_conversion_writes_only_temp_file(env):
  env.audio("a.mp3", steps=1, hang=1.5)
  snapshots = []  # dst listings taken while ffmpeg was running

  def running():
    with env.app.processes_lock:
      return any(p.poll() is None for p in env.app.active_processes)

  def snapshot():
    if running():
      listing = dst_files(env)
      if running():  # Still running after the listing: nothing was renamed meanwhile
        snapshots.append(listing)
    if not env.app.processing_complete:
      env.root.after(20, snapshot)

  env.root.after(0, snapshot)
  env.run()

  status = env.status()
  assert snapshots, status
  assert all("a.mp3" not in s for s in snapshots), snapshots
  assert any(s == ["a.mp3.part"] for s in snapshots), snapshots
  assert dst_files(env) == ["a.mp3"], status
  assert read_output(env.dst / "a.mp3")["complete"], status


def test_killed_conversion_leaves_nothing(env):
  """Shutdown kills ffmpeg mid-run (is_shutting_down + kill_active_processes(), as on_closing()
  does). The window is kept alive here: destroying it while a worker still touches Tk blocks the
  worker until the GUI-thread-safety fix."""
  env.audio("a.mp3", steps=1, hang=10)
  state = {"killed": False, "deadline": time.monotonic() + 20}

  def kill_when_running():
    if not state["killed"] and ((env.dst / "a.mp3.part").exists() or (env.dst / "a.mp3").exists()):
      state["killed"] = True
      env.app.is_shutting_down = True
      env.app.kill_active_processes()
    threads = getattr(env.app, "threads", [])
    if (state["killed"] and threads and not any(t.is_alive() for t in threads))         or time.monotonic() > state["deadline"]:
      env.root.quit()
      return
    env.root.after(20, kill_when_running)

  env.root.after(0, env.app.start_processing)
  env.root.after(20, kill_when_running)
  env.root.mainloop()

  assert state["killed"]
  assert not any(t.is_alive() for t in env.app.threads)
  assert dst_files(env) == []
