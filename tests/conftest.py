"""Shared fixtures for the tempo.py test-suite.

Key pieces:

* ``fake_bin``  - placeholder ``ffmpeg.exe`` / ``ffprobe.exe``; launching them runs fakes/fake_tool.py
                  with the Python interpreter (no test executables are ever started).
* ``make_app``  - factory creating an ``AudioProcessor`` on a hidden Tk root, with the config/log
                  files redirected into ``tmp_path`` and all messageboxes stubbed (recorded in
                  ``env.dialogs``). The real ``tempo_config.ini`` is never touched.
* ``env.audio(relpath, **spec)`` - creates a fake "audio" file in the source dir.
* ``env.run()`` - runs a full processing session inside ``mainloop()`` and returns once
                  processing is complete and all worker threads have exited.

NOTE: pytest's logging plugin installs handlers on the root logger, so ``logging.basicConfig``
is a no-op inside the test process. Test logging-setup behaviour in a subprocess.
"""
import configparser
import gc
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import tkinter as tk

APP_DIR = Path(__file__).resolve().parent.parent
FAKES_DIR = Path(__file__).resolve().parent / "fakes"
if str(APP_DIR) not in sys.path:
  sys.path.insert(0, str(APP_DIR))

import tempo  # noqa: E402

REAL_CONFIG = APP_DIR / "tempo_config.ini"
REAL_LOG = APP_DIR / "tempo.log"

# NO executables are created or launched for the fake tools. Unsigned test .exe files trigger
# antivirus prompts (e.g. Norton CyberCapture) on every launch. Instead ``fake_bin`` creates
# placeholder (non-executable) ffmpeg.exe / ffprobe.exe files, so the app's existence checks pass,
# and patches subprocess.Popen._execute_child (so it also applies to Popen subclasses and to
# subprocess.run) to start ``python fakes/fake_tool.py <args>`` with the signed Python interpreter
# whenever the program is one of those placeholders. Popen.args keeps the original command.
# TEMPO_FAKE_EXE tells fake_tool.py which tool it emulates.
_PLACEHOLDER = b"placeholder for the tempo.py test-suite - never executed\n"
_FAKE_PROGRAMS = {}  # normcased placeholder path -> path of fake_tool.py


def _redirect_fake_tools(original):
  def _execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, *rest):
    if isinstance(args, (list, tuple)) and args:
      tool = _FAKE_PROGRAMS.get(os.path.normcase(os.path.abspath(str(args[0]))))
      if tool is not None:
        env = dict(os.environ if env is None else env)
        env["TEMPO_FAKE_EXE"] = str(args[0])
        args = [sys.executable, tool, *[str(x) for x in args[1:]]]
        executable = None
    return original(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, *rest)
  return _execute_child


def _file_digest(path):
  return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


class FakeTaskbar(tempo.TaskbarProgress):
  """TaskbarProgress with its state logic, but recording instead of calling Windows:
  ``shown`` lists ("state", TBPF value) / ("value", percent) in call order, ``flashes`` counts flash()."""

  def __init__(self, window):
    super().__init__(window)
    self.shown = []
    self.flashes = 0

  def _show_state(self, state):
    self.shown.append(("state", state))

  def _show_value(self, percent):
    self.shown.append(("value", percent))

  def _flash(self):
    self.flashes += 1


@pytest.fixture(autouse=True)
def _fake_taskbar(monkeypatch):
  """Apps built by the tests never touch the real taskbar (see test_taskbar_progress.py)."""
  monkeypatch.setattr(tempo, "TaskbarProgress", FakeTaskbar)


@pytest.fixture(scope="session", autouse=True)
def _protect_real_files():
  """Fails the session if tests modified the real config file next to tempo.py."""
  before = _file_digest(REAL_CONFIG)
  yield
  assert _file_digest(REAL_CONFIG) == before, "tests must not modify the real tempo_config.ini"


@pytest.fixture(scope="session")
def fake_bin(tmp_path_factory):
  """Directory with placeholder ffmpeg.exe / ffprobe.exe whose launches are redirected to
  fakes/fake_tool.py (see _redirect_fake_tools). Returns path to ffmpeg.exe."""
  d = tmp_path_factory.mktemp("fakebin")
  tool = str(FAKES_DIR / "fake_tool.py")
  for name in ("ffmpeg.exe", "ffprobe.exe"):
    (d / name).write_bytes(_PLACEHOLDER)
    _FAKE_PROGRAMS[os.path.normcase(str(d / name))] = tool
  original = subprocess.Popen._execute_child
  subprocess.Popen._execute_child = _redirect_fake_tools(original)
  yield str(d / "ffmpeg.exe")
  subprocess.Popen._execute_child = original
  _FAKE_PROGRAMS.clear()


def write_config(path, **values):
  cfg = configparser.ConfigParser()
  cfg["DEFAULT"] = {k: str(v) for k, v in values.items()}
  with open(path, "w") as f:
    cfg.write(f)


def read_output(path):
  """Parses an output file written by the fake ffmpeg. Returns dict (or raises)."""
  with open(path, "r", encoding="utf-8") as f:
    return json.loads(f.read())


def status_text(app):
  return app.status_text.get("1.0", tk.END)


def run_processing(app, timeout=30.0, settle=0.15):
  """Runs app.start_processing() inside mainloop(); returns when processing completed and every
  worker thread has exited (plus `settle` seconds for queued GUI callbacks).
  Raises AssertionError on timeout. Do not use for runs that are expected to never start
  (e.g. validation failures) - call app.start_processing() directly instead."""
  root = app.master
  state = {"threads": [], "error": None, "timed_out": False, "done_at": None}
  deadline = time.monotonic() + timeout

  def finished():
    scan_thread = getattr(app, "scan_thread", None)
    return (app.processing_complete and not any(t.is_alive() for t in state["threads"])
            and not (scan_thread is not None and scan_thread.is_alive()))

  def poll():
    now = time.monotonic()
    # Workers start once the (background) scan finished, after start_processing() returned
    state["threads"] = list({*state["threads"], *getattr(app, "threads", [])})
    if state["done_at"] is None and finished():
      state["done_at"] = now
    if state["done_at"] is not None and now - state["done_at"] >= settle:
      root.quit()
      return
    if now > deadline:
      state["timed_out"] = True
      root.quit()
      return
    root.after(20, poll)

  def start():
    try:
      app.start_processing()
    except BaseException as e:  # surface exceptions from the Tk callback
      state["error"] = e
      root.quit()
      return
    state["threads"] = list(getattr(app, "threads", []))
    root.after(20, poll)

  root.after(0, start)
  root.mainloop()
  # Pick up threads started after start_processing() returned (if any).
  state["threads"] = list({*state["threads"], *getattr(app, "threads", [])})
  if state["error"] is not None:
    raise state["error"]
  if state["timed_out"]:
    raise AssertionError(f"processing did not finish within {timeout}s; status:\n{status_text(app)}")
  return state


def pump(root, seconds=0.2):
  """Runs the Tk mainloop for `seconds` (lets after() callbacks / queued GUI updates run)."""
  root.after(int(seconds * 1000), root.quit)
  root.mainloop()


@pytest.fixture
def make_app(tmp_path, monkeypatch, fake_bin):
  """Factory: make_app(config=None|dict|False, before_app=None) -> env namespace.

  config=None  -> write a sensible default test config (fake ffmpeg, tmp src/dst, 2 threads)
  config=dict  -> default test config updated with these values (a value of None removes the key)
  config=False -> do not write any config file (first-run scenario)
  before_app   -> optional callable(root), called with the Tk root before AudioProcessor is built
  """
  # Collect earlier tests' Tk objects now, on the main thread: if the GC finalised their Tk
  # Variables later on a worker/reader thread, that thread could block forever in Tk.
  gc.collect()
  cfg_path = tmp_path / "tempo_config.ini"
  log_path = tmp_path / "tempo.log"
  src = tmp_path / "src"
  dst = tmp_path / "dst"
  src.mkdir()
  dst.mkdir()
  monkeypatch.setattr(tempo, "DFLT_CONFIG_FILE", str(cfg_path))
  monkeypatch.setattr(tempo, "DFLT_LOG_FILE", str(log_path))

  dialogs = []

  def _dialog(kind):
    def f(*args, **kwargs):
      dialogs.append((kind, args, kwargs))
      return True
    return f

  for kind in ("showerror", "showwarning", "showinfo", "askyesno", "askokcancel", "askyesnocancel"):
    monkeypatch.setattr(tempo.messagebox, kind, _dialog(kind))

  created = []

  def factory(config=None, before_app=None):
    if config is not False:
      values = dict(
        ffmpeg_path=fake_bin, tempo=2.0, src_dir=str(src), dst_dir=str(dst), n_threads=2,
        overwrite_option="Skip existing files", preset="Preset1: High quality",
        process_current_folder_only="false", preserve_timestamps="True",
      )
      values.update(config or {})
      values = {k: v for k, v in values.items() if v is not None}
      write_config(cfg_path, **values)
    root = tk.Tk()
    root.withdraw()
    if before_app is not None:
      before_app(root)
    app = tempo.AudioProcessor(root)

    def audio(relpath, **spec):
      p = src / relpath
      p.parent.mkdir(parents=True, exist_ok=True)
      p.write_text(json.dumps(spec), encoding="utf-8")
      return p

    env = SimpleNamespace(
      app=app, root=root, src=src, dst=dst, cfg_path=cfg_path, log_path=log_path,
      fake_ffmpeg=fake_bin, dialogs=dialogs, audio=audio,
      run=lambda **kw: run_processing(app, **kw),
      pump=lambda seconds=0.2: pump(root, seconds),
      status=lambda: status_text(app),
    )
    created.append(env)
    return env

  yield factory

  for env in created:
    try:
      if env.root.winfo_exists():
        env.app.on_closing()
    except Exception:
      try:
        env.root.destroy()
      except Exception:
        pass
  # Close file handlers that point into this test's tmp dir (so basicConfig can be re-run).
  root_logger = logging.getLogger()
  for h in list(root_logger.handlers):
    if isinstance(h, logging.FileHandler) and str(tmp_path) in getattr(h, "baseFilename", ""):
      root_logger.removeHandler(h)
      h.close()


@pytest.fixture
def env(make_app):
  """An app created with the default test config."""
  return make_app()
