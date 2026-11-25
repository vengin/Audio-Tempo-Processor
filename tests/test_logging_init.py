"""File logging (tempo.log) must be set up before anything is logged.

Runs the app in a clean interpreter: inside pytest the root logger already has handlers, so
logging.basicConfig() is a no-op there and the bug cannot be observed in-process.
"""
import subprocess
import sys

from conftest import APP_DIR, write_config

# Child script: create the app once (config/log redirected, messageboxes stubbed) and exit.
_CHILD = r'''
import sys
import tkinter as tk

app_dir, cfg_path, log_path = sys.argv[1:4]
sys.path.insert(0, app_dir)
import tempo

tempo.DFLT_CONFIG_FILE = cfg_path
tempo.DFLT_LOG_FILE = log_path
for kind in ("showerror", "showwarning", "showinfo", "askyesno", "askokcancel", "askyesnocancel"):
  setattr(tempo.messagebox, kind, lambda *args, **kwargs: True)

root = tk.Tk()
root.withdraw()
app = tempo.AudioProcessor(root)
app.is_shutting_down = True  # lets the status update thread exit
app.status_update_thread.join(5)
root.destroy()
'''


def run_app_once(tmp_path, with_config):
  """Starts the app in a subprocess; returns (completed process, lines of the last log session)."""
  cfg_path = tmp_path / "tempo_config.ini"
  log_path = tmp_path / "tempo.log"
  if with_config:
    write_config(cfg_path, ffmpeg_path="ffmpeg.exe", tempo=1.5, src_dir="", dst_dir="", n_threads=2)
  script = tmp_path / "child.py"
  script.write_text(_CHILD, encoding="utf-8")
  proc = subprocess.run(
    [sys.executable, str(script), str(APP_DIR), str(cfg_path), str(log_path)],
    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
  assert proc.returncode == 0, f"child failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
  assert log_path.exists(), "tempo.log was not created"
  lines = log_path.read_text(errors="replace").splitlines()
  starts = [i for i, line in enumerate(lines) if "START OF LOG" in line]
  assert starts, f"no session separator in tempo.log:\n{lines}"
  return proc, lines[starts[-1] + 1:]


def test_first_run_logs_go_to_log_file(tmp_path):
  proc, session = run_app_once(tmp_path, with_config=False)
  # INFO format is the bare message
  assert "Config file not found. Using defaults." in session, f"tempo.log session:\n{session}"
  assert "AudioProcessor initialized" in session
  assert "Status update thread started." in session
  # Nothing falls back to an implicit stderr handler
  assert "Config file not found" not in proc.stderr


def test_run_with_config_logs_to_log_file(tmp_path):
  proc, session = run_app_once(tmp_path, with_config=True)
  assert "AudioProcessor initialized" in session, f"tempo.log session:\n{session}"
  assert not [line for line in session if "Config file not found" in line]
  assert "AudioProcessor initialized" not in proc.stderr
