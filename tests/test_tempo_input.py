"""Tempo field: text that is not a valid tempo is rejected cleanly, and the window always closes.

tk.DoubleVar.get() raises tk.TclError (not ValueError) for non-numeric or empty text, e.g. when the
user types 'abc' or clears the field.
"""
import configparser
import logging

import pytest
import tkinter as tk
from tkinter import ttk

import tempo

NON_NUMERIC = ["abc", "", " ", "1,5", "1.5abc", "nan"]
OUT_OF_RANGE = ["0", "-1", "2.5", "inf"]


@pytest.fixture
def callback_errors(env):
  """Exceptions raised inside Tk callbacks (Tk itself only prints them to stderr)."""
  errors = []
  env.root.report_callback_exception = lambda exc, val, tb: errors.append(val)
  return errors


def tempo_entry(app):
  """The Tempo entry widget (bound to app.tempo)."""
  entries = [w for w in app.master.winfo_children()
             if isinstance(w, ttk.Entry) and str(w.cget("textvariable")) == str(app.tempo)]
  assert len(entries) == 1
  return entries[0]


def invalid_tempo_dialogs(env):
  return [d for d in env.dialogs if d[0] == "showerror" and d[1][:1] == ("Invalid Tempo",)]


def saved_tempo(env):
  cfg = configparser.ConfigParser()
  assert cfg.read(env.cfg_path)
  return cfg["DEFAULT"]["tempo"]


def destroyed(root):
  try:
    return not root.winfo_exists()
  except tk.TclError:  # "application has been destroyed"
    return True


@pytest.mark.parametrize("text", NON_NUMERIC + OUT_OF_RANGE)
def test_validate_tempo_rejects_invalid_text_with_an_error_dialog(env, text):
  env.app.tempo.set(text)
  assert env.app.validate_tempo() is False
  assert len(invalid_tempo_dialogs(env)) == 1
  assert env.dialogs == invalid_tempo_dialogs(env)


@pytest.mark.parametrize("text, value", [("2", 2.0), ("0.25", 0.25), (" 1.5 ", 1.5)])
def test_validate_tempo_accepts_valid_numbers(env, text, value):
  env.app.tempo.set(text)
  assert env.app.validate_tempo() is True
  assert env.app.tempo.get() == value
  assert env.dialogs == []


@pytest.mark.parametrize("text", NON_NUMERIC)
def test_start_processing_with_non_numeric_tempo_does_not_start(env, text):
  env.audio("a.mp3")
  env.app.tempo.set(text)

  env.app.start_processing()  # Validation fails: returns at once

  assert env.app.threads == []
  assert not (env.dst / "a.mp3").exists()
  assert str(env.app.run_button["state"]) == tk.NORMAL
  assert len(invalid_tempo_dialogs(env)) == 1


def test_run_button_with_non_numeric_tempo_shows_error_instead_of_raising(env, callback_errors):
  env.audio("a.mp3")
  env.app.tempo.set("abc")

  env.app.run_button.invoke()

  assert callback_errors == []
  assert env.app.threads == []
  assert len(invalid_tempo_dialogs(env)) == 1


@pytest.mark.parametrize("text", NON_NUMERIC + OUT_OF_RANGE)
def test_tempo_focusout_resets_invalid_text_to_default(env, callback_errors, text):
  env.app.tempo.set(text)

  tempo_entry(env.app).event_generate("<FocusOut>")

  assert callback_errors == []
  assert env.app.tempo.get() == tempo.DFLT_TEMPO
  assert len(invalid_tempo_dialogs(env)) == 1


def test_tempo_focusout_keeps_valid_tempo(env, callback_errors):
  env.app.tempo.set("1.25")

  tempo_entry(env.app).event_generate("<FocusOut>")

  assert callback_errors == []
  assert env.app.tempo.get() == 1.25
  assert env.dialogs == []


@pytest.mark.parametrize("text", NON_NUMERIC + OUT_OF_RANGE)
def test_closing_with_invalid_tempo_closes_window_and_saves_default(env, text):
  env.app.tempo.set(text)

  env.app.on_closing()

  assert destroyed(env.root)
  assert float(saved_tempo(env)) == tempo.DFLT_TEMPO
  assert env.dialogs == []  # No 'Invalid Tempo' dialog while the app is closing


def test_window_close_button_with_non_numeric_tempo_closes_window(env, callback_errors):
  env.app.tempo.set("abc")

  env.root.tk.call(env.root.protocol("WM_DELETE_WINDOW"))  # What clicking [X] runs

  assert callback_errors == []
  assert destroyed(env.root)
  assert float(saved_tempo(env)) == tempo.DFLT_TEMPO


def test_closing_saves_valid_tempo(env):
  env.app.tempo.set("1.25")

  env.app.on_closing()

  assert destroyed(env.root)
  assert float(saved_tempo(env)) == 1.25


def test_closing_destroys_window_even_if_saving_config_fails(env, monkeypatch, caplog):
  def failing_save_config():
    raise RuntimeError("config save exploded")
  monkeypatch.setattr(env.app, "save_config", failing_save_config)

  with caplog.at_level(logging.ERROR):
    env.app.on_closing()

  assert destroyed(env.root)
  assert "config save exploded" in caplog.text
