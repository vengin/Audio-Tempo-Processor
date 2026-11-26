"""The window is resizable: the folder fields, progress bars and status box follow its size."""
import tkinter as tk
from tkinter import ttk

import tempo


def resize(root, width, height):
  """Shows the window off-screen at the given size (a withdrawn window is not laid out)."""
  root.geometry(f"{width}x{height}+-4000+-4000")
  root.deiconify()
  for _ in range(20):
    root.update()
    if root.winfo_width() == width:
      break
  root.update_idletasks()


def folder_entries(root):
  return [w for w in root.winfo_children() if isinstance(w, ttk.Entry) and int(w.grid_info()["row"]) in (1, 2)]


def test_widgets_follow_the_window_size(make_app):
  env = make_app({"n_threads": 2})
  env.audio("a.mp3", duration=2)
  env.audio("b.mp3", duration=2)
  env.run()
  app, root = env.app, env.root
  bars = [app.total_progress, *app.progress_bars]
  widgets = [*folder_entries(root), *bars]
  assert len(widgets) == 2 + 3

  resize(root, 1000, 600)
  small = [w.winfo_width() for w in widgets]
  small_status = app.status_text.winfo_height()
  resize(root, 1800, 1000)
  large = [w.winfo_width() for w in widgets]
  assert all(b - a >= 700 for a, b in zip(small, large)), (small, large)
  assert app.status_text.winfo_height() - small_status >= 300

  # The bars are redrawn for the new width (border spans the whole bar)
  for bar in bars:
    border = bar.coords(bar.find_all()[0])
    assert border[2] == bar.winfo_width() - 2
  assert "100%  2/2" in app.total_progress.filename_var.get()
  root.withdraw()


def test_window_has_a_minimum_size(env):
  assert env.root.minsize() == (640, 400)
