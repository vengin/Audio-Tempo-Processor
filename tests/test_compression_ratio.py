"""The compression ratio only covers files that were converted successfully."""
import re


def reported_ratio(status):
  m = re.search(r"Compression ratio ([0-9.]+)\.", status)
  return m and m.group(1)


def test_ratio_ignores_failed_and_errored_files(make_app):
  env = make_app({"n_threads": 1})
  good = env.audio("a_good.mp3", duration=2, pad="x" * 3000)
  env.audio("b_fail.mp3", duration=2, exit_code=1, pad="y" * 20000)
  env.audio("c_probe.mp3", probe_fail=True, pad="z" * 30000)
  env.run()
  out = env.dst / "a_good.mp3"
  expected = f"{good.stat().st_size / out.stat().st_size:.2f}"
  assert reported_ratio(env.status()) == expected


def test_no_ratio_when_nothing_converted(make_app):
  env = make_app({"n_threads": 1})
  env.audio("a_fail.mp3", duration=2, exit_code=1, pad="y" * 20000)
  env.audio("b_probe.mp3", probe_fail=True)
  env.run()
  assert "0 Processed" in env.status()
  assert reported_ratio(env.status()) is None
