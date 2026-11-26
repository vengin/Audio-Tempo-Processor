"""Tk is touched only from the main thread: worker threads post plain-data events to a queue that
a main-thread pump (after()) drains, so no widget, variable or after() call comes from a worker
(Tkinter is not thread-safe: random freezes, 'main thread is not in main loop', TclErrors)."""
import threading
import time


class ThreadCheckingTk:
  """Forwards everything to the real tkapp object; records accesses made from non-main threads."""
  def __init__(self, real):
    object.__setattr__(self, "_real", real)
    object.__setattr__(self, "calls", [])

  def __getattr__(self, name):
    if threading.current_thread() is not threading.main_thread():
      self.calls.append((name, threading.current_thread().name))
    return getattr(self._real, name)


def make_checked_app(make_app, config=None):
  proxies = []

  def install(root):
    proxies.append(ThreadCheckingTk(root.tk))
    root.tk = proxies[0]

  env = make_app(config, before_app=install)
  return env, proxies[0]


def test_workers_never_touch_tk(make_app):
  env, proxy = make_checked_app(make_app, {"n_threads": 3})
  env.audio("a_ok.mp3")
  env.audio("b_exists.mp3")
  (env.dst / "b_exists.mp3").write_text("existing", encoding="utf-8")
  env.audio("c_probe.mp3", probe_fail=True)
  env.audio("d_fail.mp3", exit_code=1)
  env.audio("e_ok.mp3", steps=6, step_delay=0.05)
  env.audio("f_ok.mp3", steps=6, step_delay=0.05)

  env.run()

  app = env.app
  status = env.status()
  assert proxy.calls == [], sorted(set(proxy.calls))
  assert app.successfully_converted_files == 3, status
  assert app.skipped_files == 1, status
  assert app.error_files == 2, status
  assert "6 Files Total: 3 Processed, 1 Skipped, 2 Errors" in status, status
  assert app.total_progress.filename_var.get() == "100%  6/6"
  assert app.total_progress.progress_var.get() == 100
  # Status messages posted from worker threads still reach the status text
  assert "Processing: a_ok.mp3" in status, status
  assert "Error processing d_fail.mp3: ffmpeg exited with code 1" in status, status
  assert "Could not get audio file metadata" in status, status
  # Per-file progress bars were updated (on the main thread)
  assert all(bar.progress_var.get() == 100 for bar in app.progress_bars)


def test_second_run_uses_pump_again(make_app):
  env, proxy = make_checked_app(make_app)
  env.audio("a.mp3")
  env.audio("b.mp3")
  env.run()
  for name in ("a.mp3", "b.mp3"):
    (env.dst / name).unlink()

  env.run()

  status = env.status()
  assert proxy.calls == [], sorted(set(proxy.calls))
  assert env.app.successfully_converted_files == 2, status
  assert env.app.total_progress.filename_var.get() == "100%  2/2"


def test_closing_during_run_stops_cleanly(make_app):
  env, proxy = make_checked_app(make_app)
  env.audio("a.mp3", steps=40, step_delay=0.05)
  env.audio("b.mp3", steps=40, step_delay=0.05)
  app = env.app

  def close_when_running():
    if not app.active_processes:
      env.root.after(20, close_when_running)
      return
    app.on_closing()  # Destroys the root: mainloop() returns

  env.root.after(0, app.start_processing)
  env.root.after(20, close_when_running)
  env.root.mainloop()

  deadline = time.monotonic() + 15
  for t in app.threads:
    t.join(max(0.1, deadline - time.monotonic()))
  assert not any(t.is_alive() for t in app.threads)
  assert proxy.calls == [], sorted(set(proxy.calls))
