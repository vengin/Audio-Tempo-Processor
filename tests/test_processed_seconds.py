"""processed_seconds_arr (per-file processed seconds used for overall progress) is only accessed
under processed_seconds_arr_lock and is reset at the start of every run."""
import tempo


class LockSpyDict(dict):
  """dict recording whether app.processed_seconds_arr_lock was held on every access."""

  def __init__(self, app):
    super().__init__()
    self.app = app
    self.accesses = []  # (method, lock held)

  def _record(self, name):
    self.accesses.append((name, self.app.processed_seconds_arr_lock.locked()))

  def values(self):
    self._record("values")
    return super().values()

  def items(self):
    self._record("items")
    return super().items()

  def __setitem__(self, key, value):
    self._record("__setitem__")
    super().__setitem__(key, value)

  def __iter__(self):
    self._record("__iter__")
    return super().__iter__()


def test_processed_seconds_accessed_under_lock(make_app, monkeypatch):
  monkeypatch.setattr(tempo, "GUI_TIMEOUT", 0)  # sum on every progress update
  env = make_app({"n_threads": 2})
  for name in ("a.mp3", "b.mp3", "c.mp3", "d.mp3"):
    env.audio(name, steps=6)
  spy = LockSpyDict(env.app)
  env.app.processed_seconds_arr = spy

  env.run()

  assert "4 Files Total: 4 Processed" in env.status(), env.status()
  names = {name for name, _ in spy.accesses}
  assert {"__setitem__", "values"} <= names, spy.accesses
  unlocked = [a for a in spy.accesses if not a[1]]
  assert not unlocked, f"{len(unlocked)} unlocked accesses: {sorted(set(unlocked))}"


def test_processed_seconds_reset_between_runs(env):
  env.audio("a.mp3")
  env.run()
  assert set(env.app.processed_seconds_arr) == {"a.mp3"}

  (env.src / "a.mp3").unlink()
  env.audio("b.mp3")
  env.run()

  assert "1 Files Total: 1 Processed" in env.status(), env.status()
  assert set(env.app.processed_seconds_arr) == {"b.mp3"}
