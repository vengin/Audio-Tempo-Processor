"""Encoding Preset (replaces "Use compression"): Preset1: High quality, Preset2: Compressed (the old
compression), Preset3: Custom (format MP3/M4B, MP3 VBR quality or AAC bitrate, sample rate, channels).

Config: preset, custom_format, custom_mp3_quality, custom_aac_bitrate, custom_sample_rate,
custom_channels. An old config's use_compression = true/false becomes Preset2/Preset1.
"""
import configparser

import pytest

import tempo
from conftest import read_output

P1, P2, P3 = tempo.PRESETS


def opt(args, name):
  return args[args.index(name) + 1] if name in args else None


def saved(env):
  cfg = configparser.ConfigParser()
  cfg.read(env.cfg_path)
  return cfg["DEFAULT"]


def test_preset_names():
  assert tempo.PRESETS == ("Preset1: High quality", "Preset2: Compressed", "Preset3: Custom")


@pytest.mark.parametrize("config, params", [
  ({"preset": P1}, ["-codec:a", "libmp3lame", "-q:a", "2"]),
  ({"preset": P2}, ["-codec:a", "libmp3lame", "-q:a", "7", "-ar", "22050"]),
  ({"preset": P3, "custom_format": "MP3", "custom_mp3_quality": "4", "custom_sample_rate": "16000",
    "custom_channels": "Mono"}, ["-codec:a", "libmp3lame", "-q:a", "4", "-ar", "16000", "-ac", "1"]),
  ({"preset": P3, "custom_format": "MP3", "custom_mp3_quality": "0", "custom_sample_rate": "Keep",
    "custom_channels": "Keep"}, ["-codec:a", "libmp3lame", "-q:a", "0"]),
  ({"preset": P3, "custom_format": "M4B", "custom_aac_bitrate": "48k", "custom_sample_rate": "22050",
    "custom_channels": "Mono"}, ["-codec:a", "aac", "-b:a", "48k", "-ar", "22050", "-ac", "1"]),
])
def test_encoding_params(make_app, config, params):
  env = make_app(config)
  env.app.settings = env.app.snapshot_settings()
  assert tempo.encoding_params(env.app.settings) == params


@pytest.mark.parametrize("preset", [P1, P2])
def test_presets_1_and_2_write_mp3(make_app, preset):
  env = make_app({"preset": preset})
  env.audio("a.flac", duration=4)
  env.run()
  doc = read_output(env.dst / "a.mp3")
  assert doc["complete"]
  assert opt(doc["args"], "-f") == "mp3"
  assert opt(doc["args"], "-codec:a") == "libmp3lame"


def test_custom_m4b_writes_m4b_with_chapters_and_cover(make_app):
  env = make_app({"preset": P3, "custom_format": "M4B", "custom_aac_bitrate": "64k"})
  env.audio("book.mp3", duration=60, cover="mjpeg", chapters=[[0, 30, "One"], [30, 60, "Two"]])
  env.run()
  assert not (env.dst / "book.mp3").exists()
  doc = read_output(env.dst / "book.m4b")
  assert doc["complete"], env.status()
  args = doc["args"]
  assert doc["output"].endswith("book.m4b.part")
  assert opt(args, "-f") == "ipod"
  assert (opt(args, "-codec:a"), opt(args, "-b:a")) == ("aac", "64k")
  assert opt(args, "-map_chapters") == "1" and "ffmeta" in doc
  assert [args[i + 1] for i, a in enumerate(args) if a == "-map"] == ["0:a:0", "0:1"]
  assert "1 Files Total: 1 Processed" in env.status()


def test_custom_m4b_skips_an_existing_m4b(make_app):
  env = make_app({"preset": P3, "custom_format": "M4B"})
  env.audio("book.mp3", duration=4)
  (env.dst / "book.m4b").write_text("old", encoding="utf-8")
  env.run()
  assert (env.dst / "book.m4b").read_text(encoding="utf-8") == "old"
  assert env.app.skipped_files == 1


def test_custom_m4b_renames_with_the_m4b_extension(make_app):
  env = make_app({"preset": P3, "custom_format": "M4B", "overwrite_option": "Rename existing files"})
  env.audio("book.mp3", duration=4)
  (env.dst / "book.m4b").write_text("old", encoding="utf-8")
  (env.dst / "book(1).mp3").write_text("unrelated", encoding="utf-8")
  env.run()
  assert read_output(env.dst / "book(1).m4b")["complete"]
  assert (env.dst / "book.m4b").read_text(encoding="utf-8") == "old"


def test_m4b_and_mp3_sources_collide_on_the_same_m4b_output(make_app):
  env = make_app({"preset": P3, "custom_format": "M4B"})
  env.audio("book.m4b", duration=4)
  env.audio("book.mp3", duration=4)
  env.run()
  assert env.app.successfully_converted_files == 1 and env.app.error_files == 1


def test_first_run_default_is_compressed(make_app):
  env = make_app(config=False)
  assert tempo.DFLT_PRESET == P2
  assert env.app.preset_var.get() == P2


@pytest.mark.parametrize("old, preset", [("true", P2), ("false", P1)])
def test_old_use_compression_becomes_a_preset(make_app, old, preset):
  env = make_app({"use_compression": old, "preset": None})
  assert env.app.preset_var.get() == preset
  assert not env.dialogs
  env.app.save_config()
  assert saved(env)["preset"] == preset
  assert "use_compression" not in saved(env)  # Replaced by preset


def test_preset_wins_over_an_old_use_compression(make_app):
  env = make_app({"use_compression": "true", "preset": P1})
  assert env.app.preset_var.get() == P1


CUSTOM_KEYS = {
  "preset": (P3, "Preset9"),
  "custom_format": ("M4B", "OGG"),
  "custom_mp3_quality": ("3", "10"),
  "custom_aac_bitrate": ("96k", "fast"),
  "custom_sample_rate": ("44100", "8000"),
  "custom_channels": ("Mono", "Surround"),
}


def test_preset_settings_are_loaded_and_saved(make_app):
  env = make_app({k: good for k, (good, _) in CUSTOM_KEYS.items()})
  assert not env.dialogs
  env.app.save_config()
  for key, (good, _) in CUSTOM_KEYS.items():
    assert saved(env)[key] == good, key


@pytest.mark.parametrize("key", list(CUSTOM_KEYS))
def test_invalid_preset_setting_keeps_its_default(make_app, key):
  default = make_app({})
  env = make_app({key: CUSTOM_KEYS[key][1]})
  env.app.save_config()
  default.app.save_config()
  assert saved(env)[key] == saved(default)[key]
  assert [kind for kind, _, _ in env.dialogs] == ["showerror"]


def test_custom_fields_are_shown_for_preset3_only(make_app):
  env = make_app({"preset": P1})
  app = env.app
  assert not app.custom_frame.winfo_manager()
  app.preset_var.set(P3)
  env.pump(0.05)
  assert app.custom_frame.winfo_manager()
  app.custom_format.set("MP3")
  env.pump(0.05)
  assert app.mp3_quality_combo.winfo_manager() and not app.aac_bitrate_combo.winfo_manager()
  app.custom_format.set("M4B")
  env.pump(0.05)
  assert app.aac_bitrate_combo.winfo_manager() and not app.mp3_quality_combo.winfo_manager()
  app.preset_var.set(P2)
  env.pump(0.05)
  assert not app.custom_frame.winfo_manager()
