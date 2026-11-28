"""The window size and position are saved on close and restored at start (also maximized).

Saved as window_geometry ("WxH+X+Y" of the normal, not maximized window) and window_state
("normal" or "zoomed"). A position that is on no monitor any more is not used (the size is).
"""
import configparser

import pytest

import tempo


def saved(env):
  cfg = configparser.ConfigParser()
  cfg.read(env.cfg_path)
  return cfg["DEFAULT"]


def show(root):
  root.deiconify()
  for _ in range(20):
    root.update()
  root.update_idletasks()


@pytest.fixture
def on_screen(monkeypatch):
  """Every position is on a monitor (unless a test says otherwise)."""
  monkeypatch.setattr(tempo, "point_on_screen", lambda root, x, y: True)


def test_saved_geometry_is_restored(make_app, on_screen):
  env = make_app({"window_geometry": "700x450+30+40", "window_state": "normal"})
  env.root.update_idletasks()
  assert env.root.geometry() == "700x450+30+40"


def test_off_screen_position_keeps_the_size_only(make_app, monkeypatch):
  checked = []
  monkeypatch.setattr(tempo, "point_on_screen", lambda root, x, y: checked.append((x, y)) or False)
  env = make_app({"window_geometry": "700x450+-5000+40"})
  env.root.update_idletasks()
  geometry = env.root.geometry()
  assert geometry.startswith("700x450+") and "-5000" not in geometry
  assert checked == [(-5000 + 200, 40 + 10)]  # A point on the title bar


@pytest.mark.parametrize("value", ["", "big", "700x450", "0x450+1+1", "700x450+1"])
def test_missing_or_invalid_geometry_keeps_the_default(make_app, on_screen, value):
  default = make_app({})
  default.root.update_idletasks()
  env = make_app({"window_geometry": value})
  env.root.update_idletasks()
  size = lambda root: root.geometry().split("+")[0]  # Windows places every new window a bit further
  assert size(env.root) == size(default.root)
  assert not env.dialogs  # App-written value: no error dialog


def test_geometry_is_saved_on_close(make_app, on_screen):
  env = make_app()
  env.root.geometry("720x460+-4000+-4000")  # Off-screen: the test window stays invisible
  show(env.root)
  env.root.geometry("730x470+-4100+-4000")
  show(env.root)
  env.app.on_closing()
  assert saved(env)["window_geometry"] == "730x470+-4100+-4000"
  assert saved(env)["window_state"] == "normal"


def test_maximized_window_saves_its_normal_geometry(make_app, on_screen, monkeypatch):
  env = make_app()
  env.root.geometry("720x460+-4000+-4000")
  show(env.root)
  monkeypatch.setattr(env.root, "state", lambda *a: "zoomed")  # Maximized (not done for real: visible)
  env.root.geometry("1900x1000+-4000+-4000")
  show(env.root)
  env.app.on_closing()
  assert saved(env)["window_geometry"] == "720x460+-4000+-4000"
  assert saved(env)["window_state"] == "zoomed"


def test_maximized_state_is_restored(make_app, on_screen):
  calls = []

  def before_app(root):
    original = root.state
    root.state = lambda *a: calls.append(a) if a else original()

  make_app({"window_geometry": "700x450+30+40", "window_state": "zoomed"}, before_app=before_app)
  assert ("zoomed",) in calls


def test_never_shown_window_keeps_the_saved_geometry(make_app, on_screen):
  env = make_app({"window_geometry": "700x450+30+40", "window_state": "zoomed"})
  env.root.state = lambda *a: "withdrawn" if not a else None
  env.app.on_closing()  # Closed without being shown (e.g. the tests): nothing to learn from the window
  assert saved(env)["window_geometry"] == "700x450+30+40"
  assert saved(env)["window_state"] == "zoomed"
