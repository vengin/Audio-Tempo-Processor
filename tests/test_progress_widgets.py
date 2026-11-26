"""The overall progress label/bar are created once and reused by later runs (no widget pile-up)."""
import tkinter as tk
from tkinter import ttk

import tempo


def overall_widgets(root):
  labels = [w for w in root.winfo_children()
            if isinstance(w, ttk.Label) and str(w.cget("text")) == "Overall progress:"]
  bars = [w for w in root.winfo_children() if isinstance(w, tempo.CustomProgressBar)]
  return labels, bars


def test_overall_progress_widgets_not_duplicated(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files", "n_threads": 2})
  env.audio("a.mp3", duration=2)
  env.audio("b.mp3", duration=2)
  env.audio("c.mp3", duration=2)
  for _ in range(3):
    env.run()
    labels, bars = overall_widgets(env.root)
    assert len(labels) == 1
    assert len(bars) == 1 + 2  # one overall bar + one bar per thread
    assert bars.count(env.app.total_progress) == 1
    assert "100%  3/3" in env.app.total_progress.filename_var.get()
