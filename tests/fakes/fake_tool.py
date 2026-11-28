"""Fake ffmpeg / ffprobe used by the test-suite.

The test fixtures create placeholder ``ffmpeg.exe`` / ``ffprobe.exe`` files and
redirect their launches to ``python fake_tool.py <args>`` (see conftest._FakeToolPopen).
The tool to emulate is chosen from the placeholder's file name (TEMPO_FAKE_EXE env var).

"Audio" files used in tests are plain JSON documents describing how the fake
tools must behave for that file (see ``DEFAULT_SPEC``).  A file that is not
valid JSON makes ffprobe fail (like a corrupt audio file would).

The fake ffmpeg writes a JSON document to the output file::

    {"fake_ffmpeg": true, "args": [...], "input": "...", "tempo": 1.8,
     "filters": "...", "complete": true}

so tests can inspect exactly how ffmpeg was invoked.  While "encoding", the
output file holds a partial (incomplete) document, so a killed / failed run
leaves a recognisable partial file behind (``"complete"`` is missing).
"""
import json
import os
import re
import sys
import time

DEFAULT_SPEC = {
    "duration": 4.0,        # seconds reported by ffprobe
    "probe_fail": False,    # ffprobe exits with code 1
    "probe_duration": None, # raw string reported as duration (e.g. "N/A"); overrides "duration"
    "probe_delay": 0,       # seconds ffprobe sleeps before reporting (to test slow scans)
    "exit_code": 0,         # ffmpeg exit code
    "steps": 4,             # number of progress ("time=") lines ffmpeg prints
    "step_delay": 0.01,     # delay (seconds) between progress lines
    "start_delay": 0,       # seconds ffmpeg sleeps before its first progress line (start-up)
    "hang": 0,              # seconds to sleep after progress, before finishing (to test killing)
    "stderr_hex": None,     # raw bytes (hex) written to stderr before progress (e.g. invalid UTF-8)
    "no_output": False,     # ffmpeg does not create the output file
    "chapters": [],         # [[start, end, title or null], ...] reported by ffprobe -show_chapters
    "speed": "226x",        # value of "speed=" in the progress lines (e.g. "1.5x" or "N/A")
    "cover": None,          # codec of an embedded cover picture (attached_pic stream), e.g. "mjpeg"
    "video": False,         # the file has a real video stream (stream 0), e.g. a music video
}

# ffmpeg options that do NOT take a value. Every other "-xxx" option consumes the next argument.
FLAGS_WITHOUT_VALUE = {
    "-vn", "-sn", "-dn", "-y", "-n", "-hide_banner", "-stats", "-nostats", "-nostdin", "-show_chapters",
}


def load_spec(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            spec = json.load(f)
        if not isinstance(spec, dict):
            return None
    except Exception:
        return None
    merged = dict(DEFAULT_SPEC)
    merged.update(spec)
    return merged


def parse_args(argv):
    """Returns (options dict(list of values), list of positional args)."""
    opts = {}
    positional = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("-") and len(a) > 1:
            if a in FLAGS_WITHOUT_VALUE or i + 1 >= len(argv):
                opts.setdefault(a, []).append(True)
                i += 1
            else:
                opts.setdefault(a, []).append(argv[i + 1])
                i += 2
        else:
            positional.append(a)
            i += 1
    return opts, positional


def fmt_time(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds - h * 3600 - m * 60
    return f"{h:02d}:{m:02d}:{s:05.2f}"


def write_err(text):
    sys.stderr.write(text)
    sys.stderr.flush()


def fmt_chapter_time(t):
    """ffprobe-style chapter time; strings (e.g. "N/A") are reported unchanged."""
    return t if isinstance(t, str) else f"{float(t):.6f}"


def ffprobe(argv):
    opts, positional = parse_args(argv)
    if not positional:
        write_err("fake ffprobe: no input\n")
        return 1
    src = positional[-1]
    spec = load_spec(src)
    if spec is None:
        write_err(f"{src}: Invalid data found when processing input\n")
        return 1
    if spec["probe_delay"]:
        time.sleep(float(spec["probe_delay"]))
    if spec["probe_fail"]:
        write_err(f"{src}: fake probe failure\n")
        return 1
    duration = spec["probe_duration"] if spec["probe_duration"] is not None else f"{float(spec['duration']):.6f}"
    result = {"format": {"duration": duration}}
    if any("stream" in v for v in opts.get("-show_entries", [])):
        streams = [{"codec_name": "h264", "codec_type": "video", "disposition": {"attached_pic": 0}}] if spec["video"] else []
        streams.append({"codec_name": "mp3", "codec_type": "audio", "disposition": {"attached_pic": 0}})
        if spec["cover"]:
            streams.append({"codec_name": spec["cover"], "codec_type": "video", "disposition": {"attached_pic": 1}})
        result["streams"] = [{"index": i, **st} for i, st in enumerate(streams)]
    if "-show_chapters" in opts:
        result["chapters"] = [
            {"id": i, "time_base": "1/1000", "start_time": fmt_chapter_time(c[0]), "end_time": fmt_chapter_time(c[1]),
             **({"tags": {"title": c[2]}} if c[2] is not None else {})}
            for i, c in enumerate(spec["chapters"])]
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.flush()
    return 0


def ffmpeg(argv):
    opts, positional = parse_args(argv)
    src = (opts.get("-i") or [None])[0]
    if src is None or not positional:
        write_err("fake ffmpeg: missing input or output\n")
        return 1
    dst = positional[-1]
    spec = load_spec(src)
    if spec is None:
        write_err(f"{src}: Invalid data found when processing input\n")
        return 1

    filters = ",".join(str(v) for k in ("-filter:a", "-af", "-filter_complex") for v in opts.get(k, []))
    tempo = 1.0
    for factor in re.findall(r"atempo=([0-9.eE+-]+)", filters):
        if not 0.5 <= float(factor) <= 100.0:  # like real ffmpeg: atempo accepts [0.5, 100]
            write_err(f"[Parsed_atempo_0] Value {factor} for parameter 'tempo' out of range [0.5 - 100]\n")
            return 1
        tempo *= float(factor)
    out_duration = float(spec["duration"]) / tempo if tempo else 0.0

    if spec["stderr_hex"]:
        sys.stderr.flush()
        sys.stderr.buffer.write(bytes.fromhex(spec["stderr_hex"]) + b"\n")
        sys.stderr.buffer.flush()

    doc = {"fake_ffmpeg": True, "args": argv, "input": src, "output": dst,
           "tempo": tempo, "filters": filters}
    extra_inputs = (opts.get("-i") or [])[1:]
    if extra_inputs:  # Metadata input (e.g. FFMETADATA chapters): record its content for the tests
        with open(extra_inputs[0], "r", encoding="utf-8") as f:
            doc["ffmeta"] = f.read()
    out = None
    if not spec["no_output"]:
        out = open(dst, "w", encoding="utf-8")
        out.write(json.dumps(doc)[:-1])  # partial document (no closing brace)
        out.flush()

    if spec["start_delay"]:
        time.sleep(float(spec["start_delay"]))
    steps = max(1, int(spec["steps"]))
    for i in range(1, steps + 1):
        t = out_duration * i / steps
        write_err(f"size=  {i * 64}KiB time={fmt_time(t)} bitrate=  44.9kbits/s speed={spec['speed']:>5}\r")
        if out is not None:
            out.write(" ")
            out.flush()
        time.sleep(float(spec["step_delay"]))

    if spec["hang"]:
        time.sleep(float(spec["hang"]))

    code = int(spec["exit_code"])
    if out is not None:
        if code == 0:
            out.seek(0)
            out.truncate()
            doc["complete"] = True
            out.write(json.dumps(doc))
        out.close()
    if code != 0:
        write_err(f"\nfake ffmpeg: conversion failed with code {code}\n")
    else:
        write_err("\n")
    return code


def main():
    exe = os.environ.get("TEMPO_FAKE_EXE") or sys.argv[0]  # set by conftest._FakeToolPopen
    tool = os.path.splitext(os.path.basename(exe))[0].lower()
    argv = sys.argv[1:]
    if tool == "ffprobe":
        return ffprobe(argv)
    return ffmpeg(argv)


if __name__ == "__main__":
    sys.exit(main())
