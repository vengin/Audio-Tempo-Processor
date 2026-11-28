"""Keep cover art: an embedded cover picture (attached_pic stream) is copied into the output.

A real video stream (e.g. a music video) is still dropped, and so is a cover the MP3 format
cannot hold. The option is on by default and saved in the config as keep_cover_art.
"""
import configparser

import pytest

import tempo
from conftest import read_output


def opt_values(args, name):
  return [args[i + 1] for i, a in enumerate(args) if a == name]


@pytest.mark.parametrize("spec, cover", [
  ({}, None),
  ({"cover": "mjpeg"}, 1),
  ({"cover": "png"}, 1),
  ({"cover": "mjpeg", "video": True}, 2),  # The real video stream (0) is not the cover
  ({"video": True}, None),
  ({"cover": "webp"}, None),  # MP3 (ID3) can only hold JPEG/PNG pictures
])
def test_get_metadata_info_finds_the_cover(env, spec, cover):
  f = env.audio("a.m4b", duration=5, **spec)
  seconds, ok, chapters, cover_stream = env.app.get_metadata_info(env.fake_ffmpeg, str(f))
  assert (seconds, ok, chapters, cover_stream) == (5, True, [], cover)


@pytest.mark.parametrize("preset", ["Preset1: High quality", "Preset2: Compressed"])
def test_cover_is_copied_into_the_output(make_app, preset):
  env = make_app({"preset": preset})
  env.audio("book.m4b", duration=60, cover="mjpeg", chapters=[[0, 30, "One"], [30, 60, "Two"]])
  env.run()
  doc = read_output(env.dst / "book.mp3")
  assert doc["complete"], env.status()
  args = doc["args"]
  assert "-vn" not in args
  assert opt_values(args, "-map") == ["0:a:0", "0:1"]
  assert opt_values(args, "-c:v") == ["copy"]  # The picture is not re-encoded
  last_input = max(i for i, a in enumerate(args) if a == "-i")
  assert args.index("-map") > last_input  # Output options follow the chapters input


def test_cover_art_off_drops_the_cover(make_app):
  env = make_app({"keep_cover_art": "false"})
  env.audio("book.m4b", duration=10, cover="mjpeg")
  env.run()
  args = read_output(env.dst / "book.mp3")["args"]
  assert "-vn" in args and "-map" not in args and "-c:v" not in args


@pytest.mark.parametrize("spec", [{}, {"video": True}, {"cover": "webp"}])
def test_without_a_usable_cover_the_command_is_unchanged(env, spec):
  env.audio("a.m4a", duration=10, **spec)
  env.run()
  args = read_output(env.dst / "a.mp3")["args"]
  assert "-vn" in args and "-map" not in args and "-c:v" not in args


def test_keep_cover_art_is_on_by_default(make_app):
  env = make_app()
  assert tempo.DFLT_KEEP_COVER_ART is True
  assert env.app.keep_cover_art.get() is True


@pytest.mark.parametrize("value, expected", [("false", False), ("true", True)])
def test_keep_cover_art_is_loaded_and_saved(make_app, value, expected):
  env = make_app({"keep_cover_art": value})
  assert env.app.keep_cover_art.get() is expected
  env.app.keep_cover_art.set(not expected)
  env.app.save_config()
  saved = configparser.ConfigParser()
  saved.read(env.cfg_path)
  assert saved["DEFAULT"].getboolean("keep_cover_art") is (not expected)


def test_invalid_keep_cover_art_keeps_the_default(make_app):
  env = make_app({"keep_cover_art": "maybe"})
  assert env.app.keep_cover_art.get() is True
  assert any("keep_cover_art" in str(d[1]) for d in env.dialogs if d[0] == "showerror")


def test_setting_is_taken_when_run_starts(make_app):
  env = make_app()
  env.audio("book.m4b", duration=10, cover="mjpeg")
  original = env.app.get_metadata_info

  def probe(*args, **kwargs):
    env.app.keep_cover_art.set(False)  # Changed while the scan is running: affects the next run only
    return original(*args, **kwargs)

  env.app.get_metadata_info = probe
  env.run()
  assert opt_values(read_output(env.dst / "book.mp3")["args"], "-map") == ["0:a:0", "0:1"]
