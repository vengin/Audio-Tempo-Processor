"""Tempo filter: ffmpeg's atempo accepts only factors in [0.5, 2.0] (newer builds up to 100), so
tempos below 0.5 must be expressed as a chain of atempo filters whose product is the tempo."""
import math

import pytest

from conftest import read_output

TEMPOS = [2.0, 1.8, 1.0, 0.5, 0.3, 0.1, 0.01]


def filter_value(cmd):
  """The -filter:a value of an ffmpeg command."""
  assert cmd.count("-filter:a") == 1
  return cmd[cmd.index("-filter:a") + 1]


def atempo_factors(value):
  """Parses 'atempo=a,atempo=b,...' into a list of factor strings."""
  parts = value.split(",")
  assert all(p.startswith("atempo=") for p in parts), value
  return [p[len("atempo="):] for p in parts]


@pytest.mark.parametrize("preset", ["Preset1: High quality", "Preset2: Compressed", "Preset3: Custom"])
@pytest.mark.parametrize("tempo", TEMPOS)
def test_atempo_chain_factors_in_range_and_product_matches(env, tempo, preset):
  env.app.tempo.set(tempo)
  env.app.preset_var.set(preset)

  env.app.settings = env.app.snapshot_settings()  # Normally taken by start_processing()
  factors = atempo_factors(filter_value(env.app.generate_ffmpeg_command("in.mp3", "out.mp3")))

  values = [float(f) for f in factors]
  assert all(0.5 <= v <= 2.0 for v in values), factors
  assert math.isclose(math.prod(values), tempo, rel_tol=1e-6), factors
  assert all(len(f) <= 12 for f in factors), factors  # no float noise like 0.6000000000000001


@pytest.mark.parametrize("tempo", [2.0, 1.8, 1.0, 0.5])
def test_tempo_in_range_uses_single_atempo(env, tempo):
  env.app.tempo.set(tempo)
  env.app.settings = env.app.snapshot_settings()  # Normally taken by start_processing()
  factors = atempo_factors(filter_value(env.app.generate_ffmpeg_command("in.mp3", "out.mp3")))
  assert len(factors) == 1
  assert float(factors[0]) == tempo


def test_tempo_0_3_chain_is_clean(env):
  env.app.tempo.set(0.3)
  env.app.settings = env.app.snapshot_settings()  # Normally taken by start_processing()
  value = filter_value(env.app.generate_ffmpeg_command("in.mp3", "out.mp3"))
  assert value == "atempo=0.5,atempo=0.6"


def test_end_to_end_tempo_below_half(env):
  env.app.tempo.set(0.3)
  env.audio("a.mp3", duration=4)

  env.run()

  out = env.dst / "a.mp3"
  assert out.exists(), env.status()
  doc = read_output(out)
  assert doc.get("complete"), doc
  assert math.isclose(doc["tempo"], 0.3, rel_tol=1e-6)


@pytest.mark.parametrize("text", ["0", "-1", "2.5"])
def test_invalid_tempo_message_matches_accepted_range(env, text):
  env.app.tempo.set(text)
  assert env.app.validate_tempo() is False
  errors = [d for d in env.dialogs if d[0] == "showerror"]
  assert len(errors) == 1
  assert errors[0][1] == ("Invalid Tempo", "Tempo must be greater than 0 and at most 2.")
