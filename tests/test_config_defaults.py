"""load_config(): defaults on first run; every config key is parsed on its own, with its own fallback.

A missing key silently keeps its default. An invalid value keeps the default and is reported (one
dialog listing all invalid keys + a log entry) without stopping the remaining keys from loading.
"""
import logging

import pytest
import tkinter as tk

import tempo
from conftest import read_output

DEFAULTS = {
  "ffmpeg_path": tempo.DFLT_FFMPEG_PATH,
  "tempo": tempo.DFLT_TEMPO,
  "src_dir": tempo.DFLT_SRC_DIR,
  "dst_dir": tempo.DFLT_DST_DIR,
  "n_threads": tempo.DFLT_N_THREADS,
  "overwrite_option": tempo.DFLT_OVERWRITE_OPTION,
  "preset": tempo.DFLT_PRESET,
  "process_current_folder_only": tempo.DFLT_PROCESS_CURRENT_FOLDER_ONLY,
  "preserve_timestamps": tempo.DFLT_PRESERVE_TIMESTAMPS,
}

# Valid non-default values (on top of the default test config, which supplies ffmpeg/src/dst paths)
CUSTOM = dict(
  tempo=1.25, n_threads=3, overwrite_option="Rename existing files",
  preset="Preset3: Custom", process_current_folder_only="true", preserve_timestamps="False",
)
CUSTOM_PARSED = dict(
  tempo=1.25, n_threads=3, overwrite_option="Rename existing files",
  preset="Preset3: Custom", process_current_folder_only=True, preserve_timestamps=False,
)

INVALID_VALUES = [
  ("tempo", "abc"), ("tempo", "0"), ("tempo", "-1"), ("tempo", "2.5"), ("tempo", "nan"),
  ("n_threads", "x"), ("n_threads", "0"), ("n_threads", "99"), ("n_threads", "2.5"),
  ("overwrite_option", "Sometimes"),
  ("preset", "Preset9"),
  ("process_current_folder_only", "maybe"),
  ("preserve_timestamps", "maybe"),
]

BOOL_KEYS = ["process_current_folder_only", "preserve_timestamps"]
BOOL_SPELLINGS = [
  ("true", True), ("True", True), ("yes", True), ("on", True), ("1", True),
  ("false", False), ("False", False), ("no", False), ("off", False), ("0", False),
]


def settings(app):
  """Current values of all configurable Tk variables (keyed like the config file)."""
  return {
    "ffmpeg_path": app.ffmpeg_path.get(),
    "tempo": app.tempo.get(),
    "src_dir": app.src_dir.get(),
    "dst_dir": app.dst_dir.get(),
    "n_threads": app.n_threads.get(),
    "overwrite_option": app.overwrite_options.get(),
    "preset": app.preset_var.get(),
    "process_current_folder_only": app.process_current_folder_var.get(),
    "preserve_timestamps": app.preserve_timestamps.get(),
  }


def expected(env, **changes):
  """Settings expected from the default test config + CUSTOM, updated with `changes`."""
  values = dict(ffmpeg_path=env.fake_ffmpeg, src_dir=str(env.src), dst_dir=str(env.dst), **CUSTOM_PARSED)
  values.update(changes)
  return values


def types(values):
  return {k: type(v) for k, v in values.items()}


def dialog_text(dialog):
  _, args, kwargs = dialog
  return "\n".join(str(a) for a in (*args, *kwargs.values()))


def test_first_run_initialises_every_setting_to_its_default(make_app):
  env = make_app(config=False)
  assert settings(env.app) == DEFAULTS
  assert types(settings(env.app)) == types(DEFAULTS)
  assert env.dialogs == []


def test_first_run_processes_files_once_folders_are_chosen(make_app):
  env = make_app(config=False)
  app = env.app
  # What a first-time user does: point to ffmpeg and pick the folders, keep everything else
  app.ffmpeg_path.set(env.fake_ffmpeg)
  app.src_dir.set(str(env.src))
  app.dst_dir.set(str(env.dst))
  env.audio("a.mp3", duration=9)

  env.run(timeout=15)

  doc = read_output(env.dst / "a.mp3")
  assert doc["complete"] and doc["tempo"] == tempo.DFLT_TEMPO
  assert "1 Files Total: 1 Processed" in env.status()
  assert str(app.run_button["state"]) == tk.NORMAL
  assert env.dialogs == []


@pytest.mark.parametrize("key", list(DEFAULTS))
def test_missing_key_is_defaulted_silently_and_other_keys_still_load(make_app, key):
  env = make_app({**CUSTOM, key: None})
  assert settings(env.app) == expected(env, **{key: DEFAULTS[key]})
  assert env.dialogs == []


@pytest.mark.parametrize("key, value", INVALID_VALUES)
def test_invalid_value_falls_back_to_default_and_other_keys_still_load(make_app, key, value):
  env = make_app({**CUSTOM, key: value})
  assert settings(env.app) == expected(env, **{key: DEFAULTS[key]})
  assert types(settings(env.app)) == types(DEFAULTS)
  assert [kind for kind, _, _ in env.dialogs] == ["showerror"]
  assert f"{key} = {value}" in dialog_text(env.dialogs[0])


def test_invalid_keys_are_reported_in_a_single_dialog_and_logged(make_app, caplog):
  bad = {"tempo": "abc", "n_threads": "x", "preset": "Preset9", "overwrite_option": "Sometimes"}
  with caplog.at_level(logging.WARNING):
    env = make_app({**CUSTOM, **bad})

  assert settings(env.app) == expected(env, **{k: DEFAULTS[k] for k in bad})
  assert len(env.dialogs) == 1
  text = dialog_text(env.dialogs[0])
  for key, value in bad.items():
    assert f"{key} = {value}" in text
  logged = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
  assert len([m for m in logged if all(f"{k} = {v}" in m for k, v in bad.items())]) == 1, logged


@pytest.mark.parametrize("key, text, value", [
  ("n_threads", "1", 1), ("n_threads", str(tempo.DFLT_N_THREADS_MAX), tempo.DFLT_N_THREADS_MAX),
  ("tempo", "2", 2.0), ("tempo", "0.25", 0.25),
])
def test_boundary_values_are_accepted(make_app, key, text, value):
  env = make_app({key: text})
  assert settings(env.app)[key] == value
  assert env.dialogs == []


@pytest.mark.parametrize("text, value", BOOL_SPELLINGS)
@pytest.mark.parametrize("key", BOOL_KEYS)
def test_boolean_keys_accept_configparser_spellings(make_app, key, text, value):
  env = make_app({key: text})
  assert settings(env.app)[key] is value
  assert env.dialogs == []


def test_save_config_round_trips_all_settings(make_app):
  env = make_app(CUSTOM)
  before = settings(env.app)
  assert before == expected(env)
  env.app.on_closing()  # Saves the config, like closing the window

  restarted = make_app(config=False)  # Reads the file saved above
  assert settings(restarted.app) == before
  assert env.dialogs == []


def append_to_config(text):
  """before_app for make_app: adds raw lines to the test config, as a git merge or a hand edit can."""
  def before(root):
    with open(tempo.DFLT_CONFIG_FILE, "a") as f:
      f.write(text)
  return before


def test_a_key_given_twice_uses_its_last_value_and_is_saved_once(make_app):
  env = make_app(CUSTOM, before_app=append_to_config("n_threads = 4\n"))  # CUSTOM has n_threads = 3
  assert settings(env.app) == expected(env, n_threads=4)
  assert env.dialogs == []

  env.app.on_closing()  # The saved file has the key once
  assert [line.split("=")[0].strip() for line in env.cfg_path.read_text().splitlines()].count("n_threads") == 1
  restarted = make_app(config=False)
  assert settings(restarted.app) == expected(env, n_threads=4)
  assert env.dialogs == []


def test_unreadable_lines_are_ignored_and_reported_and_the_rest_loads(make_app, caplog):
  # Git conflict markers, as left in the file by a merge (e.g. git stash pop) that could not combine changes
  markers = "<<<<<<< Updated upstream\nn_threads = 4\n=======\nn_threads = 5\n>>>>>>> Stashed changes\n"
  with caplog.at_level(logging.WARNING):
    env = make_app(CUSTOM, before_app=append_to_config(markers))

  assert settings(env.app) == expected(env, n_threads=5)
  assert [kind for kind, _, _ in env.dialogs] == ["showerror"]
  text = dialog_text(env.dialogs[0])
  assert "<<<<<<< Updated upstream" in text and ">>>>>>> Stashed changes" in text
  assert [r for r in caplog.records if r.levelno >= logging.WARNING and "<<<<<<< Updated upstream" in r.getMessage()]

  env.app.on_closing()  # Saves a clean file: it reads back without a report
  restarted = make_app(config=False)
  assert settings(restarted.app) == expected(env, n_threads=5)
  assert len(env.dialogs) == 1


def test_a_config_without_its_section_header_uses_defaults_and_is_reported(make_app):
  def write(root):
    with open(tempo.DFLT_CONFIG_FILE, "w") as f:
      f.write("tempo = 1.25\n")
  env = make_app(config=False, before_app=write)
  assert settings(env.app) == DEFAULTS
  assert [kind for kind, _, _ in env.dialogs] == ["showerror"]
  assert "tempo = 1.25" in dialog_text(env.dialogs[0])


def test_first_run_saves_defaults_that_load_back_cleanly(make_app):
  env = make_app(config=False)
  env.app.on_closing()

  restarted = make_app(config=False)
  assert settings(restarted.app) == DEFAULTS
  assert env.dialogs == []


def test_start_processing_never_starts_zero_workers(env):
  env.app.n_threads.set(0)  # Not reachable from the GUI/config any more: safety net only
  env.audio("a.mp3")

  state = env.run(timeout=10)

  assert read_output(env.dst / "a.mp3")["complete"]
  assert len(state["threads"]) == 1
  assert str(env.app.run_button["state"]) == tk.NORMAL
