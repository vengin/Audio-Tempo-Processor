"""Next to "Number of threads" the app shows how many logical processors this PC has."""
from tkinter import ttk

import tempo


def labels(root):
  found = []

  def walk(w):
    for c in w.winfo_children():
      if isinstance(c, ttk.Label):
        found.append(str(c.cget("text")))
      walk(c)
  walk(root)
  return found


def test_shows_the_logical_processors(make_app, monkeypatch):
  monkeypatch.setattr(tempo.os, "cpu_count", lambda: 12)
  env = make_app({})
  assert "This PC: 12 logical processors" in labels(env.root)
  assert env.app.n_threads_combo.winfo_manager() == "pack"  # Next to the combobox, in the same row


def test_no_label_if_the_count_is_unknown(make_app, monkeypatch):
  monkeypatch.setattr(tempo.os, "cpu_count", lambda: None)
  env = make_app({})
  assert not [text for text in labels(env.root) if "logical processors" in text]
