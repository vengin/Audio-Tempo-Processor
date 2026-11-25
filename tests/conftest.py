"""Shared fixtures for the tempo.py test-suite.

Key pieces:

* ``fake_bin``  - a directory with fake ``ffmpeg.exe`` / ``ffprobe.exe`` (see fakes/fake_tool.py).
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
import hashlib
import io
import json
import logging
import os
import shutil
import sys
import threading
import time
import zipfile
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

# The launcher stub is kept byte-for-byte constant (it only runs the sibling fake_tool.py), so
# antivirus software only scans the new executable once (the first launch can take a long time).
_STUB_MAIN = (
  b"import os, runpy, sys\n"
  b"exe = os.path.abspath(sys.argv[0])\n"
  b"runpy.run_path(os.path.join(os.path.dirname(exe), 'fake_tool.py'),"
  b" init_globals={'LAUNCHER_EXE': exe}, run_name='__main__')\n"
)


def _build_launcher_exe():
  from pip._vendor.distlib.scripts import ScriptMaker
  launcher = ScriptMaker(None, None)._get_launcher("t")
  shebang = ('#!"%s"\n' % sys.executable).encode("utf-8")
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("__main__.py", _STUB_MAIN)
  return launcher + shebang + buf.getvalue()


def _file_digest(path):
  return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


@pytest.fixture(scope="session", autouse=True)
def _protect_real_files():
  """Fails the session if tests modified the real config file next to tempo.py."""
  before = _file_digest(REAL_CONFIG)
  yield
  assert _file_digest(REAL_CONFIG) == before, "tests must not modify the real tempo_config.ini"


@pytest.fixture(scope="session")
def fake_bin(tmp_path_factory):
  """Directory containing fake ffmpeg.exe / ffprobe.exe. Returns path to ffmpeg.exe."""
  d = tmp_path_factory.mktemp("fakebin")
  exe = _build_launcher_exe()
  for name in ("ffmpeg.exe", "ffprobe.exe"):
    (d / name).write_bytes(exe)
  shutil.copy(FAKES_DIR / "fake_tool.py", d / "fake_tool.py")
  return str(d / "ffmpeg.exe")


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
    return app.processing_complete and not any(t.is_alive() for t in state["threads"])

  def poll():
    now = time.monotonic()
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
  """Factory: make_app(config=None|dict|False) -> env namespace.

  config=None  -> write a sensible default test config (fake ffmpeg, tmp src/dst, 2 threads)
  config=dict  -> default test config updated with these values (a value of None removes the key)
  config=False -> do not write any config file (first-run scenario)
  """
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

  def factory(config=None):
    if config is not False:
      values = dict(
        ffmpeg_path=fake_bin, tempo=2.0, src_dir=str(src), dst_dir=str(dst), n_threads=2,
        overwrite_option="Skip existing files", use_compression="false",
        process_current_folder_only="false", preserve_timestamps="True",
      )
      values.update(config or {})
      values = {k: v for k, v in values.items() if v is not None}
      write_config(cfg_path, **values)
    root = tk.Tk()
    root.withdraw()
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
