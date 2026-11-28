"""Chapter times are divided by the tempo (ffmpeg's atempo keeps the source chapter times)."""
import os
import tempfile

import pytest

import tempo
from conftest import read_output

CHAPTERS = [[0, 20, "One"], [20, 40, "Глава=2; #x"], [40, 60.5, None]]


@pytest.fixture
def tmp_tempdir(tmp_path, monkeypatch):
  """Temporary chapter files go to an own directory, so leftovers can be checked."""
  d = tmp_path / "tmpdir"
  d.mkdir()
  monkeypatch.setattr(tempfile, "tempdir", str(d))
  return d


def opt(args, name):
  return args[args.index(name) + 1] if name in args else None


def test_ffmeta_escape():
  assert tempo.ffmeta_escape("a=b;c#d\\e\nf") == "a\\=b\\;c\\#d\\\\e\\\nf"
  assert tempo.ffmeta_escape("Глава 1") == "Глава 1"


def test_write_scaled_chapters(tmp_tempdir):
  path = tempo.write_scaled_chapters(tempo.parse_chapters([
    {"start_time": "0.000000", "end_time": "20.000000", "tags": {"title": "One"}},
    {"start_time": "20.000000", "end_time": "60.500000"},
  ]), 2.0)
  try:
    assert os.path.dirname(path) == str(tmp_tempdir)
    with open(path, encoding="utf-8") as f:
      assert f.read() == (";FFMETADATA1\n"
                          "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=10000\ntitle=One\n"
                          "[CHAPTER]\nTIMEBASE=1/1000\nSTART=10000\nEND=30250\n")
  finally:
    os.remove(path)


def test_get_metadata_info_returns_chapters(env):
  f = env.audio("a.m4b", duration=60.5, chapters=CHAPTERS)
  seconds, ok, chapters, cover = env.app.get_metadata_info(env.fake_ffmpeg, str(f))
  assert (seconds, ok) == (60, True)
  assert chapters == [(0.0, 20.0, "One"), (20.0, 40.0, "Глава=2; #x"), (40.0, 60.5, None)]


@pytest.mark.parametrize("compression", ["false", "true"])
def test_chapters_are_rescaled_to_the_tempo(make_app, tmp_tempdir, compression):
  env = make_app({"tempo": 2.0, "use_compression": compression})
  env.audio("book.m4b", duration=60.5, chapters=CHAPTERS)
  env.run()
  doc = read_output(env.dst / "book.mp3")
  assert doc["complete"]
  assert doc["ffmeta"] == (";FFMETADATA1\n"
                           "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=10000\ntitle=One\n"
                           "[CHAPTER]\nTIMEBASE=1/1000\nSTART=10000\nEND=20000\ntitle=Глава\\=2\\; \\#x\n"
                           "[CHAPTER]\nTIMEBASE=1/1000\nSTART=20000\nEND=30250\n")
  args = doc["args"]
  assert opt(args, "-map_metadata") == "0" and opt(args, "-map_chapters") == "1"
  inputs = [i for i, a in enumerate(args) if a == "-i"]
  assert len(inputs) == 2
  if compression == "true":  # Output options follow the last input
    assert args.index("-codec:a") > inputs[1]
  assert list(tmp_tempdir.iterdir()) == []  # Chapters file removed


def test_tempo_one_keeps_the_source_chapters(make_app, tmp_tempdir):
  env = make_app({"tempo": 1.0})
  env.audio("book.m4b", duration=60, chapters=CHAPTERS)
  env.run()
  doc = read_output(env.dst / "book.mp3")
  assert "ffmeta" not in doc and "-map_chapters" not in doc["args"]  # ffmpeg copies them unchanged
  assert list(tmp_tempdir.iterdir()) == []


def test_file_without_chapters_has_no_metadata_input(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.audio("a.mp3", duration=10)
  env.run()
  doc = read_output(env.dst / "a.mp3")
  assert "ffmeta" not in doc and doc["args"].count("-i") == 1
  assert list(tmp_tempdir.iterdir()) == []


def test_chapters_file_removed_when_ffmpeg_fails(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.audio("bad.m4b", duration=60, chapters=CHAPTERS, exit_code=1)
  env.audio("good.m4b", duration=60, chapters=CHAPTERS)
  env.run()
  assert env.app.error_files == 1 and env.app.successfully_converted_files == 1
  assert list(tmp_tempdir.iterdir()) == []


def test_unreadable_chapters_do_not_fail_the_file(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.audio("a.m4b", duration=60, chapters=[["N/A", 10, "One"]])
  env.run()
  doc = read_output(env.dst / "a.mp3")
  assert doc["complete"] and "ffmeta" not in doc
  assert env.app.successfully_converted_files == 1
