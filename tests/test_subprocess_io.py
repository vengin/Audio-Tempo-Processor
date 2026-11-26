"""ffmpeg/ffprobe I/O: output is decoded as UTF-8 with replacement (undecodable stderr bytes must
not end the stderr reader, which would stop progress and stop draining the pipe), stdin is
detached (DEVNULL, plus -nostdin) and ffmpeg's unread stdout is not a pipe."""
import subprocess

import tempo
from conftest import read_output

# Invalid in UTF-8 and undefined in cp1252 (0x81, 0x8d, 0x8f, 0x90, 0x9d)
BAD_BYTES = "818d8f909dff"


def test_undecodable_stderr_does_not_stop_progress(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3", duration=4.0, stderr_hex=BAD_BYTES)

  env.run()

  status = env.status()
  assert "1 Files Total: 1 Processed" in status, status
  assert "Errors" not in status, status
  assert read_output(env.dst / "a.mp3").get("complete")
  # The progress lines after the bad bytes were still parsed: full output duration (4.0 / 2.0)
  assert env.app.processed_seconds_arr.get("a.mp3") == 2.0, env.app.processed_seconds_arr


def test_ffmpeg_and_ffprobe_stdin_detached(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  env.audio("a.mp3")
  calls = []
  real_popen, real_run = subprocess.Popen, subprocess.run

  def popen_spy(*args, **kwargs):
    calls.append(("Popen", args, kwargs))
    return real_popen(*args, **kwargs)

  def run_spy(*args, **kwargs):
    calls.append(("run", args, kwargs))
    return real_run(*args, **kwargs)

  monkeypatch.setattr(tempo.subprocess, "Popen", popen_spy)
  monkeypatch.setattr(tempo.subprocess, "run", run_spy)

  env.run()

  assert "1 Files Total: 1 Processed" in env.status(), env.status()
  probes = [c for c in calls if c[0] == "run" and "ffprobe" in str(c[1][0][0]).lower()]
  ffmpegs = [c for c in calls if c[0] == "Popen" and "ffmpeg" in str(c[1][0][0]).lower()]
  assert probes and ffmpegs, calls
  for kind, args, kwargs in probes + ffmpegs:
    assert kwargs.get("stdin") == subprocess.DEVNULL, (kind, kwargs)
    assert kwargs.get("encoding") == "utf-8" and kwargs.get("errors") == "replace", (kind, kwargs)
  for kind, args, kwargs in ffmpegs:
    assert "-nostdin" in args[0], args[0]
    assert kwargs.get("stdout") == subprocess.DEVNULL, kwargs
    assert kwargs.get("stderr") == subprocess.PIPE, kwargs
  assert "-nostdin" in read_output(env.dst / "a.mp3")["args"]
