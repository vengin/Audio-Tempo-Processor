import tkinter as tk
from tkinter import filedialog
from tkinter import ttk
from tkinter import scrolledtext
from tkinter import messagebox
from datetime import datetime
import json
import configparser
import os
import subprocess
import threading
import queue
import time
import logging
import re
import shutil
import collections
import math
import tempfile
import ctypes
import sys
import uuid
from collections import namedtuple

# Default values for the application
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DFLT_FFMPEG_PATH = "d:/PF/_Tools/ffmpeg/bin/ffmpeg.exe"  # Change this if your ffmpeg path is different.
DFLT_SRC_DIR = ""
DFLT_DST_DIR = ""
DFLT_TEMPO = 1.8
DFLT_N_THREADS = 4
DFLT_N_THREADS_MAX = 16
DFLT_CONFIG_FILE = os.path.join(SCRIPT_DIR, "tempo_config.ini")
DFLT_LOG_FILE = os.path.join(SCRIPT_DIR, "tempo.log")
AUD_EXT = ('.mp3', '.m4a', '.m4b', '.wav', '.ogg', '.flac', '.ac3')
TMP_EXT = '.part'  # ffmpeg writes '<name>.mp3.part'; renamed to '<name>.mp3' on success (also .m4b)
OVERWRITE_OPTIONS = ("Skip existing files", "Overwrite existing files", "Rename existing files")
DFLT_OVERWRITE_OPTION = "Skip existing files"  # Skip by default
# Encoding presets: Preset1/2 write MP3; Preset3 writes the custom format with the custom options
PRESETS = ("Preset1: High quality", "Preset2: Compressed", "Preset3: Custom")
DFLT_PRESET = "Preset2: Compressed"  # Speed-up and compress (e.g. for an MP3 player with little storage)
OUTPUT_FORMATS = {"MP3": (".mp3", "mp3"), "M4B": (".m4b", "ipod")}  # custom format -> (extension, ffmpeg muxer)
MP3_QUALITIES = tuple(str(q) for q in range(10))  # LAME VBR -q:a (0: best, 9: smallest)
AAC_BITRATES = ("32k", "48k", "64k", "96k", "128k", "192k")
SAMPLE_RATES = ("Keep", "44100", "22050", "16000")
CHANNELS = ("Keep", "Mono")
DFLT_CUSTOM_FORMAT = "MP3"
DFLT_CUSTOM_MP3_QUALITY = "7"
DFLT_CUSTOM_AAC_BITRATE = "64k"
DFLT_CUSTOM_SAMPLE_RATE = "22050"
DFLT_CUSTOM_CHANNELS = "Keep"
DFLT_PROCESS_CURRENT_FOLDER_ONLY = False # Process subfolders by default
DFLT_PRESERVE_TIMESTAMPS = True
DFLT_SHOW_REMAINING_TIME = True  # Remaining time (ETA) on the progress bars
DFLT_KEEP_COVER_ART = True  # Copy an embedded cover picture into the output
COVER_CODECS = ("mjpeg", "png")  # Cover pictures an MP3 (ID3 APIC frame) can hold
GUI_TIMEOUT = 0.3 # in seconds
FILL_COLOR = "#A8D8A8"  # Progress bar fill (green)
CANCELLED_FILL_COLOR = "#FF9999"  # Progress bar fill of a file stopped by Cancel (red)
GUI_PUMP_INTERVAL = 50 # in ms; how often the main thread drains the GUI event queue
UPDATE_STATUS_TIMEOUT = 1 # in seconds
KILL_TIMEOUT = 1.0 # in seconds; total grace time for terminated ffmpeg processes before they are killed
SHUTDOWN_TIMEOUT = 5.0 # in seconds; total time on_closing() waits for workers to finish their cleanup
RATE_WINDOW = 5.0 # in seconds; remaining times use the speeds measured over this recent window
RATE_MIN_SPAN = 3.0 # in seconds; no remaining time is shown before a speed was measured over this long
TIME_LEFT_INTERVAL = 1.0 # in seconds; how often the shown remaining times change
MIN_TIME_LEFT = 0.001 # in seconds; a file still running shows at least 0:01 (times are rounded up)

# Immutable snapshot of the processing settings, taken when a run starts (plain values, resolved paths)
ProcessingSettings = namedtuple("ProcessingSettings", (
  "ffmpeg_path", "tempo", "src_dir", "dst_dir", "n_threads", "overwrite_option",
  "preset", "custom_format", "custom_mp3_quality", "custom_aac_bitrate", "custom_sample_rate", "custom_channels",
  "process_current_folder_only", "preserve_timestamps", "show_remaining_time", "keep_cover_art"))


def output_format(settings):
  """(extension, ffmpeg muxer) of the outputs: MP3, or the custom format of Preset3."""
  return OUTPUT_FORMATS[settings.custom_format if settings.preset == PRESETS[2] else "MP3"]


def encoding_params(settings):
  """ffmpeg audio encoding options of the preset."""
  if settings.preset == PRESETS[0]:  # High quality: LAME VBR ~190 kbps, source sample rate
    return ["-codec:a", "libmp3lame", "-q:a", "2"]
  if settings.preset != PRESETS[2]:  # Compressed (the former "Use compression")
    return ["-codec:a", "libmp3lame", "-q:a", "7", "-ar", "22050"]
  if settings.custom_format == "M4B":
    params = ["-codec:a", "aac", "-b:a", settings.custom_aac_bitrate]
  else:
    params = ["-codec:a", "libmp3lame", "-q:a", settings.custom_mp3_quality]
  if settings.custom_sample_rate != "Keep":
    params += ["-ar", settings.custom_sample_rate]
  if settings.custom_channels == "Mono":
    params += ["-ac", "1"]
  return params


def ffprobe_path_for(ffmpeg_path):
  """ffprobe next to ffmpeg, with the same extension ('.exe' on Windows, none elsewhere)."""
  return os.path.join(os.path.dirname(ffmpeg_path), "ffprobe" + os.path.splitext(ffmpeg_path)[1])


def find_ffmpeg_on_path():
  """Path of an ffmpeg on PATH that has ffprobe next to it, or None."""
  ffmpeg_path = shutil.which("ffmpeg")
  if ffmpeg_path and os.path.isfile(ffprobe_path_for(ffmpeg_path)):
    return os.path.normpath(ffmpeg_path)
  return None


def ffmeta_escape(text):
  """Escapes the special characters of the FFMETADATA format."""
  for ch in ("\\", "=", ";", "#", "\n"):
    text = text.replace(ch, "\\" + ch)
  return text


def find_cover_stream(ffprobe_streams):
  """Index of the first embedded cover picture (attached_pic) an MP3 can hold, or None.
  A real video stream (e.g. of a music video) is not a cover."""
  for stream in ffprobe_streams:
    try:
      if (stream.get("codec_type") == "video" and (stream.get("disposition") or {}).get("attached_pic") == 1
          and stream.get("codec_name") in COVER_CODECS):
        return int(stream["index"])
    except (AttributeError, KeyError, TypeError, ValueError):
      continue  # Unusable stream entry: no cover from it
  return None


def parse_chapters(ffprobe_chapters):
  """ffprobe's "chapters" JSON list -> [(start_seconds, end_seconds, title or None)]."""
  chapters = []
  for ch in ffprobe_chapters:
    chapters.append((float(ch["start_time"]), float(ch["end_time"]), (ch.get("tags") or {}).get("title")))
  return chapters


def write_scaled_chapters(chapters, tempo):
  """Writes the chapters, with their times divided by tempo, to a temporary FFMETADATA file and
  returns its path. ffmpeg's atempo filter does not adjust chapter times: without this they would
  keep the source times and point past the end of the sped-up audio. The caller removes the file."""
  lines = [";FFMETADATA1"]
  for start, end, title in chapters:
    lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start / tempo * 1000)}", f"END={round(end / tempo * 1000)}"]
    if title:
      lines.append(f"title={ffmeta_escape(title)}")
  fd, path = tempfile.mkstemp(prefix="tempo_chapters_", suffix=".ffmeta.txt")
  with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
  return path


def format_eta(seconds):
  """Remaining time as 'M:SS' or 'H:MM:SS', e.g. 75 -> '1:15', 3725 -> '1:02:05'."""
  seconds = max(0, int(round(seconds)))
  hours, rest = divmod(seconds, 3600)
  minutes, seconds = divmod(rest, 60)
  return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def time_left_text(seconds):
  """Remaining (wall-clock) time for a progress bar, rounded up (a converting file shows at least
  0:01), e.g. '1:15'; '' if unknown (None) or none left (e.g. at 100%, ffmpeg finishing)."""
  return format_eta(math.ceil(seconds)) if seconds is not None and seconds > 0 else ""


class RateMeter:
  """Recent rate of a growing amount (e.g. audio seconds converted per wall-clock second), measured
  over the last `window` seconds. A recent rate follows speed changes (e.g. a file speeds up once
  the other files finished), unlike ffmpeg's speed= (an average since the file started)."""
  def __init__(self, window=RATE_WINDOW, min_span=None):
    self.window = window
    # A rate measured over a shorter time (e.g. ffmpeg start-up) is not used
    self.min_span = RATE_MIN_SPAN if min_span is None else min_span
    self.samples = collections.deque()  # (time, amount), oldest first

  def add(self, t, amount):
    self.samples.append((t, amount))
    # Drop samples older than the window, but keep one at (or just beyond) the window start
    while len(self.samples) > 2 and t - self.samples[1][0] >= self.window:
      self.samples.popleft()

  def rate(self):
    """Amount per second over the window; 0 if not yet measurable."""
    if len(self.samples) < 2:
      return 0
    (t0, a0), (t1, a1) = self.samples[0], self.samples[-1]
    return (a1 - a0) / (t1 - t0) if t1 - t0 >= self.min_span and a1 > a0 else 0

  def time_left(self, remaining_amount):
    """Seconds needed for remaining_amount at the recent rate; None if the rate is unknown."""
    rate = self.rate()
    return max(0, remaining_amount) / rate if rate > 0 else None


class TaskbarProgress:
  """Overall progress on the window's taskbar button (Windows ITaskbarList3; main thread only):
  green while processing, yellow while paused, red after failures or Cancel, none when idle.
  Does nothing where it is not available (not Windows, COM error): it never disturbs a run."""
  NOPROGRESS, NORMAL, ERROR, PAUSED = 0, 2, 4, 8  # TBPF_* states
  CLSID_TASKBARLIST = "56FDF344-FD6D-11d0-958A-006097C9A090"
  IID_ITASKBARLIST3 = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"
  HR_INIT, SET_PROGRESS_VALUE, SET_PROGRESS_STATE = 3, 9, 10  # ITaskbarList3 vtable indexes

  def __init__(self, window):
    self.window = window
    self.state = self.NOPROGRESS
    self.value = None  # Percent shown (None: no progress shown)
    self._taskbar = None  # ITaskbarList3 pointer, created on first use (see _com)
    self._unavailable = sys.platform != "win32"

  def start(self):
    """A run started: green, empty."""
    self._set(self.NORMAL, 0)

  def set_value(self, percent):
    """Overall progress (0..100) of the run; ignored when no run is shown (e.g. after clear())."""
    if self.state != self.NOPROGRESS:
      self._set(self.state, percent)

  def set_paused(self, paused):
    """Yellow while a file is paused, green again when none is (only while the bar is green/yellow)."""
    if paused and self.state == self.NORMAL:
      self._set(self.PAUSED, None)
    elif not paused and self.state == self.PAUSED:
      self._set(self.NORMAL, None)

  def error(self):
    """The run had failures or was cancelled: red at the progress reached, until the next run."""
    self._set(self.ERROR, None)

  def clear(self):
    """No progress on the taskbar button."""
    self._set(self.NOPROGRESS, None)

  def flash(self):
    """Flashes the taskbar button (when the window is not in front), e.g. when a run finished."""
    self._flash()

  def _set(self, state, percent):
    state_changed = state != self.state
    if state_changed:
      self.state = state
      self._show_state(state)
    if state == self.NOPROGRESS:
      self.value = None
    elif percent is not None:
      percent = max(0, min(100, int(round(percent))))
      if percent != self.value or state_changed:
        self.value = percent
        self._show_value(percent)

  # Windows calls (replaced by a recording fake in the tests)
  def _hwnd(self):
    """Handle of the top-level window (the taskbar button's window), None if it is gone."""
    try:
      return int(self.window.wm_frame(), 16)
    except (tk.TclError, ValueError, AttributeError):
      return None

  def _com(self):
    """The ITaskbarList3 object; None if not available (only tried once)."""
    if self._taskbar is None and not self._unavailable:
      try:
        ole32 = ctypes.WinDLL("ole32")  # Own instance: argtypes do not affect other users
        ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED; already initialised: fine
        ole32.CoCreateInstance.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        ole32.CoCreateInstance.restype = ctypes.HRESULT  # Failure: OSError
        guid = lambda s: (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)
        taskbar = ctypes.c_void_p()
        ole32.CoCreateInstance(guid(self.CLSID_TASKBARLIST), None, 1,  # CLSCTX_INPROC_SERVER
                               guid(self.IID_ITASKBARLIST3), ctypes.byref(taskbar))
        self._taskbar = taskbar
        self._call(self.HR_INIT, ())
      except Exception as e:
        logging.debug(f"Taskbar progress not available: {e}")
        self._taskbar = None
        self._unavailable = True
    return self._taskbar

  def _call(self, index, argtypes, *args):
    """Calls method number `index` of the ITaskbarList3 vtable (an HRESULT failure raises OSError)."""
    vtable = ctypes.cast(self._taskbar, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtable[index])
    method(self._taskbar, *args)

  def _send(self, index, argtypes, *args):
    hwnd = self._hwnd() if self._com() is not None else None
    if hwnd is None:
      return
    try:
      self._call(index, argtypes, hwnd, *args)
    except Exception as e:  # E.g. the taskbar button does not exist (yet)
      logging.debug(f"Taskbar progress update failed: {e}")

  def _show_state(self, state):
    self._send(self.SET_PROGRESS_STATE, (ctypes.c_void_p, ctypes.c_int), state)

  def _show_value(self, percent):
    self._send(self.SET_PROGRESS_VALUE, (ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_ulonglong), percent, 100)

  def _flash(self):
    if sys.platform != "win32":
      return
    hwnd = self._hwnd()
    if hwnd is None:
      return
    try:
      from ctypes import wintypes

      class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
      user32 = ctypes.WinDLL("user32")
      user32.GetForegroundWindow.restype = wintypes.HWND
      if user32.GetForegroundWindow() == hwnd:
        return  # The user is looking at the window already
      info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 2, 1, 0)  # FLASHW_TRAY, once
      user32.FlashWindowEx.argtypes = (ctypes.POINTER(FLASHWINFO),)
      user32.FlashWindowEx(ctypes.byref(info))
    except Exception as e:
      logging.debug(f"Taskbar flash failed: {e}")


class CustomProgressBar(tk.Canvas):
  """
  Custom progress bar class for displaying processing progress.
  Inherits from tkinter Canvas widget.
  """
  def __init__(self, master, use_bold_font=False, *args, **kwargs):
    super().__init__(master, *args, **kwargs)
    self.progress_var = tk.DoubleVar()
    self.filename_var = tk.StringVar()
    self.info_var = tk.StringVar()  # Remaining time shown at the right edge (see set_info)

    # Set bald font based on parameter
    self.text_font = ('TkDefaultFont', 9, 'bold') if use_bold_font else ('TkDefaultFont', 9)
    # Remaining time: fixed-width digits, so the changing numbers do not jitter
    self.info_font = ('Consolas', 8)

    # Bind configure event to handle resizing
    self.bind("<Configure>", self.draw_progress_bar)
    self.fill_color = FILL_COLOR

    # Initial draw
    self.draw_progress_bar()


  #############################################################################
  def draw_progress_bar(self, event=None):
    """Redraws the progress bar based on current progress and filename."""
    self.delete("all")  # Clear canvas

    # Get current dimensions
    width = self.winfo_width()
    height = self.winfo_height()

    # Calculate progress width
    progress = self.progress_var.get()
    fill_width = int((width - 5) * (progress / 100))  # Adjusted for border

    # Draw border rectangle first
#    self.create_rectangle(2, 2, width-2, height-2,  outline="black", width=1)
    self.create_rectangle(2, 2, width-2, height-2,  outline="black")

    # Draw progress fill inside the border
    if fill_width > 0:
      self.create_rectangle(2, 2, fill_width+2, height-2, fill=self.fill_color)#, outline="")

    # Draw centered text (the remaining time is drawn separately, so the filename never moves)
    self.create_text(
      width / 2, height / 2,
      text=self.filename_var.get(),
      anchor="center",
      fill="black",
      font=self.text_font  # Bald font (optionally)
    )

    # Draw the remaining time right-aligned inside the bar
    if self.info_var.get():
      self.create_text(
        width - 8, height / 2,
        text=self.info_var.get(),
        anchor="e",
        fill="#303030",
        font=self.info_font,
        tags=("info",)
      )


  #############################################################################
  def set_progress(self, value):
    """Sets the progress value and redraws the bar (the remaining time stays until the file is finished)."""
    self.progress_var.set(value)
    self.draw_progress_bar()


  #############################################################################
  def set_display_text(self, display_text, clear_info=True):
    """Sets the display text (filename), clears the remaining time (unless clear_info is False, e.g.
    the overall bar's '53%  2/4' during a run) and redraws the bar."""
    self.filename_var.set(display_text)
    if clear_info:
      self.info_var.set("")
    self.draw_progress_bar()


  #############################################################################
  def set_info(self, info):
    """Sets the remaining time shown at the right edge of the bar and redraws the bar."""
    self.info_var.set(info)
    self.draw_progress_bar()


  #############################################################################
  def prepare_new_file(self, display_text):
    """Shows a new file at 0% with no remaining time (not the previous file's 100%)."""
    self.filename_var.set(display_text)
    self.info_var.set("")
    self.progress_var.set(0)
    self.fill_color = FILL_COLOR
    self.draw_progress_bar()


  #############################################################################
  def set_cancelled(self, display_text):
    """Shows a file stopped by Cancel: red, at the progress it reached, no remaining time."""
    self.filename_var.set(display_text)
    self.info_var.set("")
    self.fill_color = CANCELLED_FILL_COLOR
    self.draw_progress_bar()


#############################################################################
class AudioProcessor:
  """
  Main class for the audio tempo changer application.
  Handles GUI interaction, configuration, and processing logic.
  """
  def __init__(self, master):
    # Set up file logging first: logging anything earlier installs an implicit
    # stderr handler, which turns the later basicConfig(filename=...) into a no-op
    self.setup_logging('INFO')  # 'INFO' or 'DEBUG' for more detailed logging

    self.master = master
    master.title("Audio Tempo Processor")

    # Pre-define elements\variables (to avoid linter warnings and errors)
    self.run_button = None
    self.overwrite_options = tk.StringVar(value=DFLT_OVERWRITE_OPTION)
    self.preset_var = tk.StringVar(value=DFLT_PRESET)
    self.custom_format = tk.StringVar(value=DFLT_CUSTOM_FORMAT)
    self.custom_mp3_quality = tk.StringVar(value=DFLT_CUSTOM_MP3_QUALITY)
    self.custom_aac_bitrate = tk.StringVar(value=DFLT_CUSTOM_AAC_BITRATE)
    self.custom_sample_rate = tk.StringVar(value=DFLT_CUSTOM_SAMPLE_RATE)
    self.custom_channels = tk.StringVar(value=DFLT_CUSTOM_CHANNELS)
    self.process_current_folder_var = tk.BooleanVar(value=DFLT_PROCESS_CURRENT_FOLDER_ONLY)
    self.show_remaining_time_var = tk.BooleanVar(value=DFLT_SHOW_REMAINING_TIME)
    self.preserve_timestamps = tk.BooleanVar(value=DFLT_PRESERVE_TIMESTAMPS)
    self.keep_cover_art = tk.BooleanVar(value=DFLT_KEEP_COVER_ART)

    # Initialize GUI variables with defaults (load_config() overrides them with config values)
    self.ffmpeg_path = tk.StringVar(value=DFLT_FFMPEG_PATH)
    self.tempo = tk.DoubleVar(value=DFLT_TEMPO)
    self.src_dir = tk.StringVar(value=DFLT_SRC_DIR)
    self.dst_dir = tk.StringVar(value=DFLT_DST_DIR)
    self.n_threads = tk.IntVar(value=DFLT_N_THREADS)

    # Load application configuration
    self.config = configparser.ConfigParser(strict=False)  # A key given twice: its last value (see load_config)
    self.load_config()

    # Init variables
    self.progress_bars = []
    self.progress_bars_idx = []
    self.active_threads = 0
    self.total_files = 0
    self.files_completed_attempt = 0
    self.successfully_converted_files = 0
    self.processed_files_lock = threading.Lock()  # Lock for thread-safe access to counters
    self.processed_files_set_lock = threading.Lock()  # Separate lock for processed_files_set
    self.processed_seconds_arr = {}
    self.processed_seconds_arr_lock = threading.Lock()  # Lock for thread-safe access (also running/pending_files)
    # Remaining times (see update_time_left): files being converted and files not started yet
    self.running_files = {}  # relative path -> {"bar", "dst_time", "processed", "rate"}
    self.pending_files = {}  # relative path -> output duration (seconds), in processing order
    self.total_meter = None  # Recent speed of all files together (see update_time_left)
    self.next_time_left_update = 0.0  # Monotonic time the shown remaining times change next
    self.total_dst_seconds = 0  # Total output duration of all files (after tempo), for the total progress
    self.total_src_seconds = 0  # Total original duration of all files, for the scan summary
    self.total_dst_sz = 0  # Output size of successfully converted files (compression ratio)
    self.total_src_sz = 0  # Source size of successfully converted files (compression ratio)
    self.error_files = 0
    self.error_reasons = {}  # relative path -> why it failed (one line), see set_error_reason()
    self.failed_files = []  # (relative path, reason) of the failed files, listed by finish_processing()
    self.skipped_files = 0
    self.status_text = None
    self.start_time = None
    self.settings = None  # ProcessingSettings of the current run (see snapshot_settings)
    self.ffmpeg_path_note = None  # Set if this run uses an ffmpeg found on PATH
    self.processing_complete = False
    self.processed_files_set = set()
    self.processing_complete_event = threading.Event()
    self.active_processes = []  # Add list to track FFMPEG processes
    self.processes_lock = threading.Lock()  # Add lock for thread-safe access
    self.finish_processing_lock = threading.Lock()  # Lock for finish_processing guard
    self.taskbar = TaskbarProgress(master)  # Overall progress on the taskbar button

    # Create GUI elements
    self.create_widgets()
    # Initialize threading components
    self.queue = queue.Queue()
    # Worker threads never touch Tk: they post plain-data events here, drained by process_gui_queue()
    self.gui_queue = queue.Queue()
    self.gui_pump_id = None  # after() id of the scheduled process_gui_queue() call
    self.threads = []
    self.scan_thread = None  # Background thread scanning the source files (see scan_files)
    self.scanning = False  # True from start_processing() until the main thread handled "scan_done"

    # Bind the save_config method to the window close event.
    self.master.protocol("WM_DELETE_WINDOW", self.on_closing)

    logging.info("AudioProcessor initialized")

    # Using this flag for more gracefull shutdown, if closing application while files are still processed
    self.is_shutting_down = False
    self.cancel_requested = False  # Cancel button: this run stops (the app stays open)


  def update_preset_fields(self):
    """Shows the custom options for Preset3: Custom only; MP3 has a VBR quality, M4B (AAC) a bitrate."""
    if self.preset_var.get() != PRESETS[2]:
      self.custom_frame.pack_forget()
      return
    self.custom_frame.pack(side=tk.LEFT)
    mp3 = self.custom_format.get() != "M4B"
    self.quality_label.config(text="Quality (0 best, 9 smallest):" if mp3 else "Bitrate:")
    self.rate_frame.pack_forget()
    (self.aac_bitrate_combo if mp3 else self.mp3_quality_combo).pack_forget()
    (self.mp3_quality_combo if mp3 else self.aac_bitrate_combo).pack(side=tk.LEFT)
    self.rate_frame.pack(side=tk.LEFT)


  def resolve_path(self, path_str):
    """Resolves relative paths against the script's directory."""
    if not path_str:
      return ""
    if os.path.isabs(path_str):
      return os.path.normpath(path_str)
    return os.path.normpath(os.path.join(SCRIPT_DIR, path_str))


  #############################################################################
  def real_path_key(self, path):
    """Normalised real path, used to compare paths (case, links, trailing slash)."""
    return os.path.normcase(os.path.realpath(path))


  #############################################################################
  def validate_dirs(self):
    """Checks source/destination folders. Shows an error and returns False if invalid."""
    src_dir = self.src_dir.get().strip()
    dst_dir = self.dst_dir.get().strip()
    msg = None
    if not src_dir:
      msg = "Please select a source folder."
    elif not os.path.isdir(self.resolve_path(src_dir)):
      msg = f"Source folder does not exist: {self.resolve_path(src_dir)}"
    elif not dst_dir:
      msg = "Please select a destination folder."
    elif self.real_path_key(self.resolve_path(src_dir)) == self.real_path_key(self.resolve_path(dst_dir)):
      msg = "Destination folder must differ from the source folder (source files would be overwritten)."
    if msg:
      logging.error(msg)
      messagebox.showerror("Invalid Folder", msg)
      return False
    return True


  #############################################################################
  def load_config(self):
    """Loads config from tempo_config.ini. Missing or invalid keys keep their defaults. The app always
    starts, also with a file that a git merge or a hand edit broke: a key given twice uses its last
    value, unreadable lines (e.g. conflict markers) are ignored and reported. Closing the app saves
    a clean file."""
    unreadable = None  # configparser error listing the lines that could not be read
    try:
      if not self.config.read(DFLT_CONFIG_FILE):
        logging.warning("Config file not found. Using defaults.")
    except configparser.Error as err:  # The readable lines are loaded all the same
      unreadable = err
      # configparser keeps a line like '=======' as a key without a name: saved, it would spoil the key above it
      self.config.remove_option(self.config.default_section, "")
    section = self.config['DEFAULT']
    invalid = []  # Invalid "key = value" entries, reported once below

    def load(key, var, get, is_valid=lambda value: True):
      """Sets var from the config key; var keeps its default if the key is missing or invalid."""
      if key not in section:
        return  # Missing key: silently keep the default
      try:
        value = get(key)
        if not is_valid(value):
          raise ValueError(value)
        var.set(value)
      except (ValueError, configparser.Error):
        invalid.append(f"{key} = {section.get(key, raw=True)}  (using {var.get()!r})")

    # Each key is parsed on its own, so one bad value does not stop the others from loading
    load('ffmpeg_path', self.ffmpeg_path, section.get)
    load('tempo', self.tempo, section.getfloat, lambda tempo: 0 < tempo <= 2)
    load('src_dir', self.src_dir, section.get)
    load('dst_dir', self.dst_dir, section.get)
    load('n_threads', self.n_threads, section.getint, lambda n: 1 <= n <= DFLT_N_THREADS_MAX)
    # Former "Use compression" checkbox: true/false becomes Preset2/Preset1 (an explicit preset wins)
    if 'use_compression' in section:
      try:
        self.preset_var.set(PRESETS[1] if section.getboolean('use_compression') else PRESETS[0])
      except ValueError:
        invalid.append(f"use_compression = {section.get('use_compression', raw=True)}  (using {self.preset_var.get()!r})")
    load('preset', self.preset_var, section.get, lambda v: v in PRESETS)
    load('custom_format', self.custom_format, section.get, lambda v: v in OUTPUT_FORMATS)
    load('custom_mp3_quality', self.custom_mp3_quality, section.get, lambda v: v in MP3_QUALITIES)
    load('custom_aac_bitrate', self.custom_aac_bitrate, section.get, lambda v: v in AAC_BITRATES)
    load('custom_sample_rate', self.custom_sample_rate, section.get, lambda v: v in SAMPLE_RATES)
    load('custom_channels', self.custom_channels, section.get, lambda v: v in CHANNELS)
    load('process_current_folder_only', self.process_current_folder_var, section.getboolean)
    load('overwrite_option', self.overwrite_options, section.get, lambda option: option in OVERWRITE_OPTIONS)
    load('preserve_timestamps', self.preserve_timestamps, section.getboolean)
    load('show_remaining_time', self.show_remaining_time_var, section.getboolean)
    load('keep_cover_art', self.keep_cover_art, section.getboolean)

    problems = []
    if unreadable:
      problems.append(f"Lines in the config file that could not be read (ignored):\n{unreadable}")
    if invalid:
      problems.append("Invalid values in the config file (defaults used instead):\n" + "\n".join(invalid))
    if problems:
      msg = "\n\n".join(problems)
      logging.warning(msg)
      messagebox.showerror("Config Error", msg)


  #############################################################################
  def save_config(self):
    """Saves application configuration to tempo_config.ini."""
    # An invalid tempo is silently saved as the default (no dialog while the app is closing)
    if self.validate_tempo(show_error=False):
      self.config['DEFAULT']['tempo'] = str(self.tempo.get())
    else:
      self.config['DEFAULT']['tempo'] = str(DFLT_TEMPO)

    self.config['DEFAULT']['n_threads'] = str(self.n_threads.get())
    self.config['DEFAULT']['ffmpeg_path'] = self.ffmpeg_path.get()
    self.config['DEFAULT']['src_dir'] = self.src_dir.get()
    self.config['DEFAULT']['dst_dir'] = self.dst_dir.get()
    self.config['DEFAULT']['overwrite_option'] = self.overwrite_options.get()
    self.config['DEFAULT'].pop('use_compression', None)  # Replaced by preset
    self.config['DEFAULT']['preset'] = self.preset_var.get()
    self.config['DEFAULT']['custom_format'] = self.custom_format.get()
    self.config['DEFAULT']['custom_mp3_quality'] = self.custom_mp3_quality.get()
    self.config['DEFAULT']['custom_aac_bitrate'] = self.custom_aac_bitrate.get()
    self.config['DEFAULT']['custom_sample_rate'] = self.custom_sample_rate.get()
    self.config['DEFAULT']['custom_channels'] = self.custom_channels.get()
    self.config['DEFAULT']['process_current_folder_only'] = str(self.process_current_folder_var.get()).lower()
    self.config['DEFAULT']['preserve_timestamps'] = str(self.preserve_timestamps.get())
    self.config['DEFAULT']['show_remaining_time'] = str(self.show_remaining_time_var.get()).lower()
    self.config['DEFAULT'].pop('window_geometry', None)  # Saved by earlier versions: the window now fits its contents
    self.config['DEFAULT'].pop('window_state', None)
    self.config['DEFAULT']['keep_cover_art'] = str(self.keep_cover_art.get()).lower()
    try:
      with open(DFLT_CONFIG_FILE, 'w') as configfile:
        self.config.write(configfile)
    except Exception as e:
      messagebox.showerror("Config Error", f"Could not save config file: {e}")


  #############################################################################
  def create_widgets(self):
    """Creates and arranges GUI elements."""
    # Resizable layout: column 1 (fields, progress bars) takes the extra width, row 7 (status) the extra height
    self.master.columnconfigure(1, weight=1)
    self.master.rowconfigure(8, weight=1)
    self.master.minsize(640, 400)  # Shrinking further would hide the controls

    # Tempo
    ttk.Label(self.master, text="Tempo:").grid(row=0, column=0, sticky=tk.W, padx=5)
    tempo_entry = ttk.Entry(self.master, textvariable=self.tempo, width=5)
    tempo_entry.grid(row=0, column=1, sticky=tk.W)
    tempo_entry.bind('<FocusOut>', self.on_tempo_focusout)

    # Source Directory Path
    ttk.Button(self.master, text="SrcDir", command=self.browse_src_dir).grid(row=1, column=0)
    ttk.Entry(self.master, textvariable=self.src_dir, width=200).grid(row=1, column=1, sticky=tk.EW, padx=(0, 5))

    # Destination Directory Path
    ttk.Button(self.master, text="DstDir", command=self.browse_dst_dir).grid(row=2, column=0)
    ttk.Entry(self.master, textvariable=self.dst_dir, width=200).grid(row=2, column=1, sticky=tk.EW, padx=(0, 5))

    # Number of threads 1-DFLT_N_THREADS_MAX
    ttk.Label(self.master, text="Number of threads:").grid(row=3, column=0, sticky=tk.W, padx=5)
    threads_frame = ttk.Frame(self.master)
    threads_frame.grid(row=3, column=1, sticky=tk.W)
    n_thread_values = list(range(1, DFLT_N_THREADS_MAX+1))  # Creates a list from 1 to DFLT_N_THREADS_MAX
    self.n_threads_combo = ttk.Combobox(threads_frame, textvariable=self.n_threads, values=n_thread_values, width=3, state="readonly")
    self.n_threads_combo.pack(side=tk.LEFT)
    # How many threads this PC can run at once (logical processors, as in Task Manager)
    if os.cpu_count():
      ttk.Label(threads_frame, text=f"{os.cpu_count()} Logical Processors").pack(side=tk.LEFT, padx=(20, 0))

    # File options in row 4
    ttk.Label(self.master, text="File Overwrite Options:").grid(row=4, column=0, sticky=tk.W, padx=5)
    file_opts_frame = ttk.Frame(self.master)
    file_opts_frame.grid(row=4, column=1, sticky=tk.W)

    self.overwrite_options_combobox = ttk.Combobox(file_opts_frame,
      textvariable=self.overwrite_options,
      values=OVERWRITE_OPTIONS,
      state="readonly")
    self.overwrite_options_combobox.pack(side=tk.LEFT)

    self.preserve_timestamps_cb = ttk.Checkbutton(file_opts_frame, text="Preserve Original Modification Time", variable=self.preserve_timestamps)
    self.preserve_timestamps_cb.pack(side=tk.LEFT, padx=(20, 0))

    # Encoding Preset; Preset3: Custom shows its options next to it
    ttk.Label(self.master, text="Encoding Preset:").grid(row=5, column=0, sticky=tk.W, padx=5)
    preset_frame = ttk.Frame(self.master)
    preset_frame.grid(row=5, column=1, sticky=tk.W)
    ttk.Combobox(preset_frame, textvariable=self.preset_var, values=PRESETS, state="readonly", width=20).pack(side=tk.LEFT)
    self.custom_frame = ttk.Frame(preset_frame)
    ttk.Label(self.custom_frame, text="Format:").pack(side=tk.LEFT, padx=(20, 2))
    ttk.Combobox(self.custom_frame, textvariable=self.custom_format, values=tuple(OUTPUT_FORMATS), state="readonly",
                 width=5).pack(side=tk.LEFT)
    self.quality_label = ttk.Label(self.custom_frame)
    self.quality_label.pack(side=tk.LEFT, padx=(15, 2))
    self.mp3_quality_combo = ttk.Combobox(self.custom_frame, textvariable=self.custom_mp3_quality, values=MP3_QUALITIES,
                                          state="readonly", width=3)
    self.aac_bitrate_combo = ttk.Combobox(self.custom_frame, textvariable=self.custom_aac_bitrate, values=AAC_BITRATES,
                                          state="readonly", width=5)
    self.rate_frame = ttk.Frame(self.custom_frame)  # Packed after the quality/bitrate field
    ttk.Label(self.rate_frame, text="Sample rate:").pack(side=tk.LEFT, padx=(15, 2))
    ttk.Combobox(self.rate_frame, textvariable=self.custom_sample_rate, values=SAMPLE_RATES, state="readonly",
                 width=6).pack(side=tk.LEFT)
    ttk.Label(self.rate_frame, text="Channels:").pack(side=tk.LEFT, padx=(15, 2))
    ttk.Combobox(self.rate_frame, textvariable=self.custom_channels, values=CHANNELS, state="readonly",
                 width=5).pack(side=tk.LEFT)
    self.preset_var.trace_add("write", lambda *args: self.update_preset_fields())
    self.custom_format.trace_add("write", lambda *args: self.update_preset_fields())
    self.update_preset_fields()

    # Process Current Folder Only Checkbox
    folder_opts_frame = ttk.Frame(self.master)
    folder_opts_frame.grid(row=6, column=1, sticky=tk.W)
    ttk.Checkbutton(folder_opts_frame, text="Keep cover art", variable=self.keep_cover_art).pack(side=tk.LEFT, padx=(0, 20))
    ttk.Checkbutton(folder_opts_frame, text="Process current folder only", variable=self.process_current_folder_var).pack(side=tk.LEFT)

    # Remaining time on the progress bars; off: not calculated at all. Fixed while processing (see start_processing)
    self.show_remaining_time_cb = ttk.Checkbutton(folder_opts_frame, text="Show remaining time", variable=self.show_remaining_time_var)
    self.show_remaining_time_cb.pack(side=tk.LEFT, padx=(20, 0))

    # Run button
    run_frame = ttk.Frame(self.master)
    run_frame.grid(row=7, column=1, pady=10)  # Added pady for vertical space
    self.run_button = tk.Button(run_frame, text="Run", command=self.start_processing, state=tk.NORMAL, height=2, width=20)
    self.run_button.pack(side=tk.LEFT)
    # Cancel button: enabled while processing (see start_processing/finish_processing)
    self.cancel_button = tk.Button(run_frame, text="Cancel", command=self.cancel_processing, state=tk.DISABLED, height=2, width=10)
    self.cancel_button.pack(side=tk.LEFT, padx=(10, 0))

    # Create a frame to hold the status_text and scrollbar
    status_frame = ttk.Frame(self.master)
    status_frame.grid(row=8, column=0, columnspan=2, sticky='nsew', padx=5, pady=5)

    # Create the status_text widget
    self.status_text = tk.Text(status_frame, height=10, width=165, wrap=tk.WORD, state=tk.DISABLED)
    self.status_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # Create the scrollbar
    scrollbar = ttk.Scrollbar(status_frame, orient=tk.VERTICAL, command=self.status_text.yview)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # Configure the status_text to use the scrollbar
    self.status_text.config(yscrollcommand=scrollbar.set)


  #############################################################################
  def browse_src_dir(self):
    """Opens a directory selection dialog for the source directory."""
    directory = filedialog.askdirectory(initialdir=self.resolve_path(self.src_dir.get()))
    if directory:  # Check if a directory was selected
      self.src_dir.set(os.path.normpath(directory))


  #############################################################################
  def browse_dst_dir(self):
    """Opens a directory selection dialog for the destination directory."""
    directory = filedialog.askdirectory(initialdir=self.resolve_path(self.dst_dir.get()))
    if directory:  # Check if a directory was selected
      self.dst_dir.set(os.path.normpath(directory))


  #############################################################################
  def check_executables(self):
    """Verifies that FFMPEG and FFPROBE executables exist. If the configured ffmpeg does not
    exist, an ffmpeg found on PATH is used instead (and replaces the configured path)."""
    ffmpeg_path = self.ffmpeg_path.get().strip()
    if not os.path.isfile(ffmpeg_path):
      found = find_ffmpeg_on_path()
      if found is None:
        return False, (f"FFMPEG not found at: {ffmpeg_path}\nand no ffmpeg (with ffprobe next to it) found on PATH."
                       "\nPlease check and update the path in the config file.")
      logging.info(f"FFMPEG not found at: {ffmpeg_path}; using {found} (found on PATH)")
      self.ffmpeg_path.set(found)
      ffmpeg_path = found

    ffprobe_path = ffprobe_path_for(ffmpeg_path)
    if not os.path.exists(ffprobe_path):
      return False, f"FFPROBE not found at: {ffprobe_path}\nIt should be in the same folder as ffmpeg."

    return True, ""


  #############################################################################
  def get_metadata_info(self, ffmpeg_path, src_file_path):
    """Gets audio file metadata using FFPROBE. Returns (duration in seconds, success, chapters, cover);
    chapters is a list of (start_seconds, end_seconds, title or None), see parse_chapters();
    cover is the stream index of an embedded cover picture an MP3 can hold, or None."""
    try:
      # Derive ffprobe_path from ffmpeg_path
      ffprobe_path = ffprobe_path_for(ffmpeg_path)
      if not os.path.exists(ffprobe_path):
        logging.error(f"FFPROBE not found at: {ffprobe_path}")
        return None, False, [], None

      ffprobe_cmd = [
        ffprobe_path, '-v', 'error',
        '-show_entries', 'format=duration:stream=index,codec_type,codec_name:stream_disposition=attached_pic',
        '-show_chapters',
        '-of', 'json',
        src_file_path
      ]
      rslt = subprocess.run(ffprobe_cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding='utf-8', errors='replace', check=True)
      info = json.loads(rslt.stdout)
      total_seconds = int(float(info['format']['duration']))  # seconds
      try:
        chapters = parse_chapters(info.get('chapters') or [])
      except (KeyError, TypeError, ValueError) as e:  # Unusable chapters must not fail the file
        logging.warning(f"Ignoring unreadable chapters of {src_file_path}: {e}")
        chapters = []
      cover = find_cover_stream(info.get('streams') or [])

    except subprocess.CalledProcessError as e:
      logging.error(f"FFPROBE error for {src_file_path}: {e.stderr}")
      return None, False, [], None
    except Exception as e:
      logging.error(f"Error getting Tag info from {src_file_path}: {e}")
      return None, False, [], None

    return total_seconds, True, chapters, cover


  #############################################################################
  def resolve_dst_path(self, dst_file_path, relative_path, overwrite_option, claimed):
    """Resolves the output path (.mp3/.m4b) of a source at scan time (single-threaded, in scan order).
    claimed maps real_path_key(output) -> relative path of the source writing it in this run.
    Returns (dst_file_path, outcome, msg); outcome is "process", "skipped" or "error"."""
    other = claimed.get(self.real_path_key(dst_file_path))  # Source already writing this output
    if other is None and not os.path.exists(dst_file_path):  # Normal output (no overwrite)
      return dst_file_path, "process", f"Processing: {relative_path}"
    if overwrite_option == "Rename existing files":  # Rename instead of overwriting
      # Next name free both on disk and among the outputs claimed in this run
      base, ext = os.path.splitext(dst_file_path)
      i = 1
      while os.path.exists(f"{base}({i}){ext}") or self.real_path_key(f"{base}({i}){ext}") in claimed:
        i += 1
      dst_file_path = f"{base}({i}){ext}"
      return dst_file_path, "process", f"Renaming: {relative_path} to {os.path.basename(dst_file_path)}"
    if other is not None:  # Two sources map to the same output: convert only the first one
      return None, "error", (f"Error processing {relative_path}: output {os.path.basename(dst_file_path)}"
                             f" is already written from {other}")
    if overwrite_option == "Overwrite existing files":  # Overwrite existing
      return dst_file_path, "process", f"Overwriting: {relative_path}"
    return None, "skipped", f"Skipping: {relative_path}"  # "Skip existing files" or unknown option


  #############################################################################
  def build_atempo_filter(self, tempo):
    """Builds an atempo filter chain; each atempo factor must be within [0.5, 2.0]."""
    # E.g. 0.3 -> "atempo=0.5,atempo=0.6" (product of the factors equals the tempo)
    factors = []
    while tempo < 0.5:
      factors.append(0.5)
      tempo /= 0.5
    factors.append(tempo)
    return ",".join(f"atempo={f:.10g}" for f in factors)  # .10g: no float noise


  #############################################################################
  def generate_ffmpeg_command(self, src_file_path, dst_file_path, chapters_file=None, cover_stream=None):
    """Generates the FFMPEG command with tempo and the encoding preset.
    chapters_file: FFMETADATA file with the rescaled chapters (see write_scaled_chapters) or None.
    cover_stream: index of the source's cover picture to copy into the output, or None (no picture)."""
    # Convert paths to string and handle potential encoding issues
    src_file_path = str(src_file_path)
    # Every file is converted to the preset's format (MP3, or M4B with Preset3: Custom)
    out_ext, muxer = output_format(self.settings)
    base, ext = os.path.splitext(str(dst_file_path))
    dst_file_path = base + out_ext + TMP_EXT  # Temporary file; process_file() renames it on success

    # Cmd example: ffmpeg.exe -i i.mp3 -codec:a libmp3lame -q:a 7 -ar 22050 -filter:a atempo=1.8 -vn -hide_banner -loglevel error -stats o.mp3 -y
    ffmpeg_command = [
      str(self.settings.ffmpeg_path),
      "-nostdin",  # Never read (interactive commands) from stdin
      "-i", src_file_path,
      "-filter:a", self.build_atempo_filter(self.settings.tempo),  # tempo audio filter
      "-vn",  # Disable video stream
#      "-b:a", f"{bit_rate}k",  # Fixed Bit-Rate
      "-f", muxer,  # Explicit format: the temporary file name does not end with .mp3/.m4b
      dst_file_path,
      "-y",  # Force overwrite output file
      # To minimize FFmpeg’s output and only show the line with progress updates
      "-hide_banner",
      "-loglevel", "error",
      "-stats",
    ]
    # Encoding options of the preset, e.g. "-codec:a libmp3lame -q:a 7 -ar 22050" (Preset2: Compressed)
    # Full cmd example: ffmpeg.exe -i i.mp3 -codec:a libmp3lame -q:a 7 -ar 22050 -filter:a atempo=1.8 -vn -hide_banner -loglevel error -stats o.mp3 -y
    ffmpeg_command[4:4] = encoding_params(self.settings)  # After "src_file_path", before "-filter:a"
    if cover_stream is not None:
      # The first audio stream and the cover picture, copied unchanged (instead of "-vn": no video at all)
      i = ffmpeg_command.index("-vn")
      ffmpeg_command[i:i + 1] = ["-map", "0:a:0", "-map", f"0:{cover_stream}", "-c:v", "copy"]
    if chapters_file:
      # Second input: tags still come from the source, chapters (rescaled to the tempo) from the file.
      # Inserted right after the source: it must precede the output options (incl. compression).
      # The file has no streams, so ffmpeg's stream selection is unchanged.
      ffmpeg_command[4:4] = ["-i", str(chapters_file), "-map_metadata", "0", "-map_chapters", "1"]

    logging.debug(f"Process File: FFMPEG command: {' '.join(ffmpeg_command)}")
    return ffmpeg_command


  #############################################################################
  def monitor_progress(self, process, progress_bar, dst_time, relative_path):
    """Monitors FFMPEG progress for each audio file and updates the progress bar."""
    q = queue.Queue()

    def read_stderr(p, q):
      try:
        # stderr is decoded as UTF-8 (errors replaced); CR-terminated progress lines split as lines
        while True:
          line = p.stderr.readline()
          if not line:
            break
          q.put(line)
      except Exception as e:
        logging.error(f"Error reading stderr: {e}")
      finally:
        q.put(None)

    stderr_thread = threading.Thread(target=read_stderr, args=(process, q))
    stderr_thread.daemon = True
    stderr_thread.start()

    last_msg_line = ""  # Last non-progress stderr line (reported if ffmpeg fails)
    meter = None  # Recent rate of this file (relative speed in update_time_left); only if remaining time is shown
    if self.settings.show_remaining_time:
      meter = RateMeter()
      meter.add(time.monotonic(), 0)  # Rate from the start until the window fills
    with self.processed_seconds_arr_lock:
      self.pending_files.pop(relative_path, None)  # Waiting -> running at once: its audio always counts
      self.running_files[relative_path] = {"bar": progress_bar, "dst_time": dst_time, "processed": 0.0, "rate": 0.0,
                                           "reported": time.monotonic()}
    try:
      while True:
        try:
          line = q.get(timeout=GUI_TIMEOUT)
          if line is None:
            break
          if "time=" not in line and line.strip():
            last_msg_line = line.strip()

          # Example output to parse:
          # size=    2560KiB time=00:07:47.20 bitrate=  44.9kbits/s speed= 226x
          match = re.search(r"time=(?P<hours>\d{2}):(?P<minutes>\d{2}):(?P<seconds>\d{2})\.(?P<milliseconds>\d{2})", line)
          if match:
            # Calculate the total seconds by converting each part to an integer/float
            processed_seconds = (
              int(match['hours']) * 3600 +
              int(match['minutes']) * 60 +
              int(match['seconds']) +
              int(match['milliseconds']) / 100.0  # Convert milliseconds to a fraction of a second
            )
            reported = time.monotonic()
            if meter:
              meter.add(reported, processed_seconds)
            with self.processed_seconds_arr_lock:
              self.processed_seconds_arr[relative_path] = processed_seconds #Store by filename
              self.running_files[relative_path].update(processed=processed_seconds, rate=meter.rate() if meter else 0.0,
                                                       reported=reported)
            progress = min(100, (processed_seconds / dst_time) * 100) if dst_time > 0 else 0 # Do not exceed 100%
            self.gui_queue.put(("progress", progress_bar, progress))
            time.sleep(GUI_TIMEOUT)

        except queue.Empty:
          if process.poll() is not None:
            break
          time.sleep(GUI_TIMEOUT)

    except Exception as e:
      logging.exception(f"Error monitoring progress for {relative_path}: {e}")
    finally:
      if not self.cancel_requested:  # Cancelled: the bar keeps the progress it reached
        self.gui_queue.put(("progress", progress_bar, 100))
      with self.processed_seconds_arr_lock:
        self.running_files.pop(relative_path, None)  # Before the event below: no later remaining time
      self.gui_queue.put(("info", progress_bar, ""))  # File finished: no remaining time
      # stderr EOF does not mean ffmpeg has exited: wait for its exit code
      return_code = None
      while process is not None:
        try:
          return_code = process.wait(timeout=GUI_TIMEOUT)
          break
        except subprocess.TimeoutExpired:
          if self.is_shutting_down:
            break  # Do not block shutdown (kill_active_processes() ends it)
        except Exception as e:
          logging.error(f"Error waiting for ffmpeg ({relative_path}): {e}")
          break
      failed = return_code != 0 and not self.stopping()
      if failed:
        msg = f"Error processing {relative_path}: ffmpeg exited with code {return_code}"
        if last_msg_line:
          msg += f": {last_msg_line}"
        logging.error(msg)
        self.post_status(msg)
        self.set_error_reason(relative_path, msg)
      stderr_thread.join()
    return return_code


  #############################################################################
  def update_time_left(self, run_finished):
    """Main thread: shows the remaining time of every running file and of the whole run, from the
    speeds measured over the last RATE_WINDOW seconds (no prediction of later speed changes):
    a file: its remaining audio / its own recent speed, minus the time since ffmpeg reported it;
            at least 0:01 until the file is finished (also at 100%, while ffmpeg finishes the file);
            none during its first RATE_MIN_SPAN seconds (speed not measured yet);
    the run: once every file left is running and has its own time, the longest file time (one file
             left: its time); before that (files waiting, or just started), all remaining audio
             (running and waiting files) / the recent speed of all files together, but at least the
             longest file time (the run cannot end before that file).
    The shown times change once every TIME_LEFT_INTERVAL, like a clock."""
    if not self.settings.show_remaining_time:
      return  # Switched off for this run: nothing calculated or shown
    now = time.monotonic()
    if now < self.next_time_left_update and not run_finished:
      return
    self.next_time_left_update = now + TIME_LEFT_INTERVAL
    with self.processed_seconds_arr_lock:
      running = [dict(entry) for entry in self.running_files.values()]
      waiting = sum(self.pending_files.values())
      has_waiting = bool(self.pending_files)
      total_processed = sum(self.processed_seconds_arr.values())
    if self.total_meter is None:
      self.total_meter = RateMeter()
    self.total_meter.add(now, total_processed)

    file_times = []
    for entry in running:
      left = max(0.0, entry["dst_time"] - entry["processed"])
      file_time = None
      if entry["rate"] > 0 and not run_finished:
        file_time = max(MIN_TIME_LEFT, left / entry["rate"] - (now - entry["reported"]))
      entry["bar"].set_info(time_left_text(file_time))
      if file_time is not None:
        file_times.append(file_time)
    total = None
    if (running or has_waiting) and not run_finished:
      if not has_waiting and len(file_times) == len(running):
        # Every file left runs and has its own time: the run ends with the slowest (one file left: its time)
        total = max(file_times)
      else:
        # Some audio has no time of its own (files waiting, or just started): all files' recent speed
        left = waiting + sum(max(0.0, entry["dst_time"] - entry["processed"]) for entry in running)
        estimates = file_times + [t for t in [self.total_meter.time_left(left)] if t is not None]
        total = max(estimates, default=None)
    self.total_progress.set_info(time_left_text(total))


  #############################################################################
  def update_total_progress(self, force=False):
    """Updates the total progress bar based on cumulative processed size (main thread only)."""
    if self.is_shutting_down:
      return

    current_time = time.time()

    # Only update GUI at specified intervals >= GUI_TIMEOUT (or when a file finished)
    if force or not hasattr(self, '_last_progress_update') or \
       (current_time - self._last_progress_update) >= GUI_TIMEOUT:
      self._last_progress_update = current_time

      # Update processed time under lock
      with self.processed_seconds_arr_lock:
        total_processed_seconds = sum(self.processed_seconds_arr.values())
      total_progress_percentage = int((total_processed_seconds / self.total_dst_seconds) * 100) if self.total_dst_seconds > 0 else 0
      total_progress_percentage = min(100, total_progress_percentage)
      logging.debug(f"ttl_prcssd_seconds={int(total_processed_seconds)}, ttl_seconds={int(self.total_dst_seconds)}, prgrss={total_progress_percentage}")

      with self.processed_files_lock:
        files_completed = self.files_completed_attempt

      total_progress_message = f"{total_progress_percentage}%  {files_completed}/{self.total_files}"

      # Wrap GUI updates in try-except
      try:
        self.total_progress.set_progress(total_progress_percentage)
        self.total_progress.set_display_text(total_progress_message, clear_info=False)  # ETA: update_time_left
        self.taskbar.set_value(total_progress_percentage)
        self.update_time_left(run_finished=files_completed >= self.total_files)
      except tk.TclError:
        logging.debug("GUI already closed, skipping progress update")
        return

      # When all files processed, set progress to 100% (might be a bit smaller/larger otherwise)
      if files_completed == self.total_files and not self.cancel_requested:  # Cancelled: progress reached
        total_progress_message = f"100%  {files_completed}/{self.total_files}"
        self.total_progress.set_progress(100)
        self.total_progress.set_display_text(total_progress_message)
        self.taskbar.set_value(100)


  #############################################################################
  def process_file(self, src_file_path, relative_path, progress_bar):
    """Processes a single audio file, handling potential overwrites."""

    with self.processed_files_set_lock:
      if relative_path in self.processed_files_set:
        return  # Skip if already processed
      self.processed_files_set.add(relative_path)
    process = None  # Define process outside try block
    tmp_dst_path = None  # Temporary ffmpeg output, removed unless the conversion succeeded
    chapters_file = None  # Temporary FFMETADATA file with the rescaled chapters, always removed
    outcome = None  # "success", "skipped" or "error"; counted once in finally
    converted_sz = None  # (source size, output size) of a successful conversion
    try:
      file_data = self.file_info[relative_path]

      # Check if file was errored during metadata gathering
      if file_data["errored"]:
        if file_data.get("error_msg"):
          self.post_status(file_data["error_msg"])
        self.set_error_reason(relative_path, file_data.get("reason") or file_data.get("error_msg"))
        self.post_bar(progress_bar, f"Error: {relative_path}", 100)
        outcome = "error"
        return  # Do not process errored files

      # Check if file should be skipped
      if file_data["skipped"]:
        self.post_bar(progress_bar, f"Skipping: {relative_path}", 100) # More explicit message
        outcome = "skipped"
        return  # Do not process skipped files

      # Destination was resolved at scan time (no destination decisions in worker threads)
      dst_file_path = file_data["dst"]
      if not file_data["replace_existing"] and os.path.exists(dst_file_path):  # Appeared after the scan
        msg = f"Skipping: {relative_path}"
        self.post_status(msg)
        logging.debug(msg)
        self.post_bar(progress_bar, msg, 100)
        outcome = "skipped"
        return
      self.post_status(file_data["msg"])
      logging.debug(file_data["msg"])
      os.makedirs(os.path.dirname(dst_file_path), exist_ok=True)

      # The destination has the preset's extension (as per generate_ffmpeg_command)
      base, ext = os.path.splitext(dst_file_path)
      final_dst_path = base + output_format(self.settings)[0]
      tmp_dst_path = final_dst_path + TMP_EXT  # ffmpeg output (see generate_ffmpeg_command)

      # Last line of defence: never let ffmpeg overwrite its own input
      if self.real_path_key(final_dst_path) == self.real_path_key(src_file_path):
        msg = f"Error processing {relative_path}: output file would overwrite the source file"
        logging.error(msg)
        self.post_status(msg)
        self.set_error_reason(relative_path, msg)
        self.post_bar(progress_bar, f"Error: {relative_path}", 100)
        outcome = "error"
        return

      # Get pre-calculated file info
      file_data = self.file_info[relative_path]
      dst_time = file_data["duration"]

      # Display processed filename in progress bar, at 0% until ffmpeg reports progress
      self.gui_queue.put(("prepare", progress_bar, os.path.basename(dst_file_path)))

      # Chapters keep their source times in ffmpeg's output: give it times divided by the tempo
      if file_data.get("chapters") and self.settings.tempo != 1:
        chapters_file = write_scaled_chapters(file_data["chapters"], self.settings.tempo)

      # Generate ffmpeg command with tempo and optional compression
      cover_stream = file_data.get("cover") if self.settings.keep_cover_art else None
      ffmpeg_command = self.generate_ffmpeg_command(src_file_path, dst_file_path, chapters_file, cover_stream)
      if self.stopping():
        return  # Never start ffmpeg while closing or cancelled
      # Start FFMPEG process for each file (n_threads); only stderr (progress) is read
      process = subprocess.Popen(
        ffmpeg_command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        encoding='utf-8', errors='replace',  # Text mode (universal newlines), never fails decoding
        bufsize=1    # Line buffered
      )
      # Add process to active processes list; on_closing() may already have killed the others
      with self.processes_lock:
        if self.stopping():
          process.kill()  # kill_active_processes() already ran (or runs after this): end it now
        else:
          self.active_processes.append(process)

      # Monitor and update each audio file processing progress
      return_code = self.monitor_progress(process, progress_bar, dst_time, relative_path)
      if return_code == 0:
        os.replace(tmp_dst_path, final_dst_path)  # Only complete outputs get the final name
        converted_sz = (os.path.getsize(src_file_path), os.path.getsize(final_dst_path))
        outcome = "success"
      elif self.cancel_requested:
        outcome = "cancelled"
        self.gui_queue.put(("cancelled", progress_bar, f"Cancelled: {relative_path}"))
      elif not self.is_shutting_down:
        outcome = "error"  # monitor_progress() already reported the failure

      # Preserve modification time if enabled and process finished successfully
      if self.settings.preserve_timestamps and not self.is_shutting_down and return_code == 0:
        try:
          original_mtime = os.stat(src_file_path).st_mtime
          # Use current access time of the destination file
          current_atime = os.stat(final_dst_path).st_atime
          os.utime(final_dst_path, (current_atime, original_mtime))
          logging.info(f"Preserved modification time for {relative_path}")
        except Exception as e:
          logging.warning(f"Failed to preserve modification time for {relative_path}: {e}")

      # Remove process from active processes list
      with self.processes_lock:
        if process in self.active_processes:
          self.active_processes.remove(process)

    except Exception as e:
      msg = f"Error processing {relative_path}: {e}"
      logging.exception(msg)
      self.post_status(msg)
      self.set_error_reason(relative_path, msg)
      outcome = "error"  # Also if the failure happened after a successful conversion
      # Do not re-raise: one bad file must not stop the worker
    finally:
      # Ensure process is removed from active processes even if error occurs
      with self.processes_lock:
        #if process and process in self.active_processes:
        if process in self.active_processes:
          self.active_processes.remove(process)
      # Failed, killed or interrupted: never leave a partial temporary output behind
      if outcome != "success" and tmp_dst_path is not None:
        try:
          if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
          if os.path.exists(tmp_dst_path):
            os.remove(tmp_dst_path)
        except Exception as e:
          logging.warning(f"Failed to remove temporary file {tmp_dst_path}: {e}")
      if chapters_file is not None:  # ffmpeg has exited (or was killed above)
        try:
          os.remove(chapters_file)
        except Exception as e:
          logging.warning(f"Failed to remove temporary chapters file {chapters_file}: {e}")
      with self.processed_seconds_arr_lock:
        self.pending_files.pop(relative_path, None)  # Not run (e.g. skipped): no longer waiting (remaining times)
      # Count each file exactly once (interrupted by shutdown: completed, but no outcome)
      with self.processed_files_lock:
        self.files_completed_attempt += 1
        if outcome == "success":
          self.successfully_converted_files += 1
          if converted_sz:
            self.total_src_sz += converted_sz[0]
            self.total_dst_sz += converted_sz[1]
        elif outcome == "skipped":
          self.skipped_files += 1
        elif outcome == "error":
          self.error_files += 1
          self.failed_files.append((relative_path, self.error_reasons.get(relative_path, "unknown error")))
      self.gui_queue.put(("file_done",))  # Main thread updates the total progress


  #############################################################################
  def set_error_reason(self, relative_path, msg):
    """Records why a file failed (any thread), for the failed files list (see finish_processing).
    The "Error processing <file>: " prefix of msg is dropped: the list shows the file name anyway."""
    prefix = f"Error processing {relative_path}: "
    reason = (msg or "unknown error").strip()
    if reason.startswith(prefix):
      reason = reason[len(prefix):]
    with self.processed_files_lock:
      self.error_reasons[relative_path] = reason.splitlines()[0] if reason else "unknown error"


  #############################################################################
  def queue_audio_files(self):
    """Find, count, queue audio files, and pre-calculate output sizes."""
    settings = self.settings  # Never read Tk variables during the scan
    self.total_files = 0
    self.queue = queue.Queue()
    self.file_info = {}  # Dictionary to store file info
    self.processed_files_set.clear()
    self.total_dst_seconds = 0
    self.total_src_seconds = 0

    last_update_time = time.time()

    resolved_src_dir = settings.src_dir
    resolved_dst_dir = settings.dst_dir
    dst_dir_key = self.real_path_key(resolved_dst_dir)
    overwrite_option = settings.overwrite_option
    claimed = {}  # real_path_key(output) -> relative path of the source writing it in this run

    for root, dirs, files in os.walk(resolved_src_dir):
      dirs.sort()  # Deterministic order: the first source claims a shared output
      # If processing only current folder, clear dirs so os.walk doesn't traverse deeper
      if settings.process_current_folder_only:
        dirs[:] = []
      # Destination inside the source tree: do not pick up its outputs as inputs
      dirs[:] = [d for d in dirs if self.real_path_key(os.path.join(root, d)) != dst_dir_key]

      for file in sorted(files):
        if self.stopping():
          return  # Closing or cancelled: stop scanning (no worker is started)
        if file.lower().endswith(AUD_EXT):
          full_path = os.path.join(root, file)
          relative_path = os.path.relpath(full_path, resolved_src_dir)
          self.queue.put((full_path, relative_path))
          self.total_files += 1

          # Resolve the output path now, so two sources never write the same output
          dst_relative_path_base, ext = os.path.splitext(relative_path)
          dst_file_path = os.path.join(resolved_dst_dir, dst_relative_path_base + output_format(settings)[0])
          dst_file_path, outcome, dst_msg = self.resolve_dst_path(dst_file_path, relative_path, overwrite_option, claimed)
          if outcome == "skipped":
            # Counted as skipped in process_file()
            self.file_info[relative_path] = {"duration": 0, "skipped": True, "errored": False}
          elif outcome == "error":
            # Output collision: reported and counted as error in process_file()
            logging.error(dst_msg)
            self.file_info[relative_path] = {"duration": 0, "skipped": False, "errored": True, "error_msg": dst_msg}
          else:
            claimed[self.real_path_key(dst_file_path)] = relative_path
            # Get audio file metadata and calculate size
            duration, success, chapters, cover = self.get_metadata_info(settings.ffmpeg_path, full_path)
            if success:
              duration_tempo = duration/settings.tempo
              self.file_info[relative_path] = {"duration": duration_tempo, "skipped": False, "errored": False,
                "dst": dst_file_path, "msg": dst_msg, "chapters": chapters, "cover": cover,
                "replace_existing": overwrite_option == "Overwrite existing files"}
              # logging.debug(f"{relative_path}: dst_est_sz_kbt={dst_est_sz_kbt}")
              dst_seconds = int(duration_tempo)
              self.total_dst_seconds += dst_seconds
              self.total_src_seconds += duration
              with self.processed_seconds_arr_lock:
                if settings.show_remaining_time:
                  self.pending_files[relative_path] = duration_tempo
              logging.debug(f"{relative_path}: dst_seconds={dst_seconds}")
            else:
              msg=f"Could not get audio file metadata for {full_path}. Marking as errored."
              logging.error(msg)
              # Reported and counted as error in process_file() (scan status lines get replaced)
              self.file_info[relative_path] = {"duration": 0, "skipped": False, "errored": True, "error_msg": msg,
                                               "reason": "ffprobe could not read the file"}

          # Update the status_text every second, replacing text (instead of adding new lines)
          current_time = time.time()
          if current_time - last_update_time >= UPDATE_STATUS_TIMEOUT:
            msg = f"{self.total_files} files analyzed, total duration: "
            if (self.total_src_seconds > 3600):  # > 1 Hour?
              msg += f"{self.total_src_seconds / (3600):.2f} Hours"
            else:
              msg += f"{self.total_src_seconds / (60):.2f} Minutes"
            self.post_status(msg, replace=True)
#            logging.info(msg)
            last_update_time = current_time

    logging.debug(f"total_dst_seconds={self.total_dst_seconds}")
    msg = f"{self.total_files} files analyzed, total duration: "
    if (self.total_src_seconds > 3600):  # > 1 Hour?
      msg += f"{self.total_src_seconds / (3600):.2f} Hours"
    else:
      msg += f"{self.total_src_seconds / (60):.2f} Minutes"

    self.post_status(msg, replace=True)
    logging.info(msg)


  #############################################################################
  def scan_files(self):
    """Scan thread: runs queue_audio_files(), then lets the main thread start the workers."""
    ok = False
    try:
      self.queue_audio_files()
      ok = True
    except Exception as e:
      msg = f"Error scanning source files: {e}"
      logging.exception(msg)
      self.post_status(msg)
    finally:
      self.gui_queue.put(("scan_done", ok))  # Last event of the scan


  #############################################################################
  def on_scan_done(self, ok):
    """Main thread: creates the progress bars and starts the workers after the scan.
    Returns False if there is nothing to process (processing already finished)."""
    self.scanning = False
    # Check, if there are no audio files to process (or the scan failed or was cancelled)
    if not ok or self.total_files == 0 or self.stopping():
      self.finish_processing(False)
      return False

    # Create progress bars dynamically
    n_progress_bars = min(self.total_files, self.settings.n_threads)
    self.progress_bars = []
    self.progress_bars_idx = []
    for i in range(n_progress_bars):
      # Create index label
      idx_label = ttk.Label(self.master, text=f"{i+1}")
      idx_label.grid(row=10+i, column=0, sticky=tk.E, padx=5)
      self.progress_bars_idx.append(idx_label)

      # Create progress bar
      progress_bar = CustomProgressBar(self.master, width=1202, height=20)
      progress_bar.grid(row=10 + i, column=1, sticky=tk.EW, padx=(0, 5))  # Redrawn on resize
      self.progress_bars.append(progress_bar)

    # Create overall (total) progress bar once; later runs reuse it (no widget pile-up)
    if getattr(self, 'total_progress', None) is None:
      ttk.Label(self.master, text="Overall progress:").grid(row=9, column=0, sticky=tk.W, padx=5)
      self.total_progress = CustomProgressBar(self.master, use_bold_font=True, width=1202, height=25)
      self.total_progress.grid(row=9, column=1, pady=10, sticky=tk.EW, padx=(0, 5))  # Place it above progress bars for processed files

    for progress_bar in self.progress_bars:
      progress_bar.set_progress(0)
    self.total_progress.set_display_text("0%  0/0")  # Also clears the previous run's remaining time
    self.total_progress.set_progress(0)

    self.start_time = time.time()
    if self.ffmpeg_path_note:
      self.update_status(self.ffmpeg_path_note)
    msg = "Starting processing..."
    self.update_status(msg)
    logging.info(msg)
    self.start_process_files_threads()
    return True


  #############################################################################
  def start_process_files_threads(self):
    """Starts the file processing threads."""
    num_threads = min(self.settings.n_threads, self.total_files)
    self.active_threads = num_threads

    # Every worker gets its own first file up front, so each progress bar shows a file. Otherwise the
    # first worker could take all quick files (skipped/errored) before the others even started.
    first_items = []
    for _ in range(num_threads):
      try:
        first_items.append(self.queue.get_nowait())
        self.queue.task_done()  # Taken out of the queue: the worker processes it directly
      except queue.Empty:
        first_items.append(None)

    for i in range(num_threads):
      thread = threading.Thread(target=self.worker, args=(i, first_items[i]), name=f"Worker-{i}")
      thread.daemon = True  # Make thread daemon so it doesn't prevent program exit
      self.threads.append(thread)
      thread.start()


  #############################################################################
  def worker(self, thread_index, first_item=None):
    """Worker function for each thread: processes first_item (if any), then files from the queue."""
    while not self.stopping():  # Check shutdown/cancel flag
      try:
        from_queue = first_item is None
        if from_queue:
          # Reduced timeout to make thread more responsive to shutdown
          file_path, relative_path = self.queue.get(timeout=0.1)
        else:
          (file_path, relative_path), first_item = first_item, None

        # Check shutdown flag immediately after getting item
        if file_path is None or self.stopping():
          if from_queue:
            self.queue.task_done()
          break

        try:
          self.process_file(file_path, relative_path, self.progress_bars[thread_index])
        except Exception as e:  # Never let one file kill the worker; continue with the next one
          if not self.is_shutting_down:
            msg = f"Error in worker {thread_index}: {e}"
            self.post_status(msg)
            logging.exception(msg)
        finally:
          if from_queue:
            self.queue.task_done()  # Exactly once per queued item

        # Check if this was the last file
        if len(self.processed_files_set) >= self.total_files:
          break

      except queue.Empty:
        # Check if all files are processed
        if len(self.processed_files_set) >= self.total_files:
          break
        continue
      except Exception as e:
        if not self.is_shutting_down:
          msg = f"Error in worker {thread_index}: {e}"
          self.post_status(msg)
          logging.exception(msg)
        continue

    # Last event of this worker; process_gui_queue() finishes processing after the last one
    self.gui_queue.put(("worker_done",))


  #############################################################################
  def stopping(self):
    """True once the run must stop: the window is closing or Cancel was confirmed."""
    return self.is_shutting_down or self.cancel_requested


  #############################################################################
  def cancel_processing(self):
    """Cancel button (main thread): after confirmation stops the run. Finished outputs are kept;
    running conversions are stopped and their unfinished outputs deleted; waiting files are not started."""
    if self.processing_complete or self.cancel_requested:
      return
    if not messagebox.askyesno("Cancel Processing",
        "Cancel processing?\n\nFinished files are kept; files being converted are stopped "
        "and their unfinished outputs deleted."):
      return
    if self.processing_complete:  # The run ended while the question was shown
      return
    self.cancel_requested = True
    self.cancel_button.config(state=tk.DISABLED)
    msg = "Cancelling..."
    self.update_status(msg)
    logging.info(msg)
    with self.processed_seconds_arr_lock:
      self.pending_files.clear()  # Waiting files will not run (remaining times)
    while True:  # Waiting files are never started
      try:
        self.queue.get_nowait()
        self.queue.task_done()
      except queue.Empty:
        break
    # Stop the running ffmpeg processes without freezing the window (kill_active_processes waits);
    # a process started after this is killed when it registers (see process_file)
    threading.Thread(target=self.kill_active_processes, name="Cancel", daemon=True).start()


  #############################################################################
  def on_closing(self):
    """Handles window closing event, saving configuration."""
    logging.info("Starting application shutdown sequence...")
    self.is_shutting_down = True
    self.stop_gui_pump()
    try:
      self.save_config()
    except Exception as e:  # A failed save must never keep the window from closing
      logging.exception(f"Error saving config: {e}")

    # Kill all FFMPEG processes first
    self.kill_active_processes()

    # The scan stops between files once is_shutting_down is set (bounded wait)
    deadline = time.monotonic() + SHUTDOWN_TIMEOUT
    if self.scan_thread is not None:
      self.scan_thread.join(timeout=SHUTDOWN_TIMEOUT)
      if self.scan_thread.is_alive():
        logging.warning("Scan thread failed to stop gracefully")

    # Clear the file processing queue and signal threads to stop
    queue_items = 0

    # Clear queue and signal threads in one pass
    while not self.queue.empty():
      try:
        self.queue.get_nowait()
        self.queue.task_done()
        queue_items += 1
      except queue.Empty:
        break

    # Add sentinel values for remaining threads
    for _ in range(len(self.threads)):
      self.queue.put((None, None))

    # Wait (bounded in total) for workers to finish their cleanup (temporary outputs);
    # workers never touch Tk, so the widgets can be destroyed afterwards
    for thread in self.threads:
      thread.join(timeout=max(0, deadline - time.monotonic()))
      if thread.is_alive():
        logging.warning(f"Worker thread {thread.name} failed to stop gracefully")

    self.master.destroy()
    logging.info("Application shutdown complete")


  #############################################################################
  def start_processing(self):
    """Starts the audio processing."""
    if not self.validate_tempo():
      return

    # Verify FFMPEG/FFPROBE paths (may replace a missing ffmpeg with one found on PATH)
    configured_ffmpeg_path = self.ffmpeg_path.get()
    success, error_msg = self.check_executables()
    if not success:
      messagebox.showerror("Executable Not Found", error_msg)
      return

    # Verify source/destination folders (never overwrite the sources)
    if not self.validate_dirs():
      return

    # Safety net: with 0 worker threads finish_processing() would never run
    if self.n_threads.get() < 1:
      self.n_threads.set(1)

    # From here on only the snapshot is used: later edits of the fields do not affect this run
    self.settings = self.snapshot_settings()

    self.status_text.config(state=tk.NORMAL)
    self.status_text.delete(1.0, tk.END)
    self.status_text.config(state=tk.DISABLED)
    # Shown with "Starting processing..." (the scan replaces the status text)
    self.ffmpeg_path_note = None
    if self.ffmpeg_path.get() != configured_ffmpeg_path:
      self.ffmpeg_path_note = f"FFMPEG not found at: {configured_ffmpeg_path}; using {self.ffmpeg_path.get()} (found on PATH)"

    self.processing_complete = False
    self.cancel_requested = False
    self.active_threads = 0
    self.files_completed_attempt = 0
    self.successfully_converted_files = 0
    self.skipped_files = 0
    self.error_files = 0
    self.error_reasons = {}
    self.failed_files = []
    self.processed_files_set.clear()
    with self.processed_seconds_arr_lock:
      self.processed_seconds_arr.clear()  # Per-run progress, drop previous run's seconds
      self.running_files.clear()
      self.pending_files.clear()
    self.total_meter = None
    self.next_time_left_update = 0.0
    self.total_src_sz = 0
    self.total_dst_sz = 0

    # Remove existing progress bars, before creating new ones
    for progress_bar in self.progress_bars:
      progress_bar.grid_forget()
      progress_bar.destroy()
    self.progress_bars.clear()

    # Remove index labels (used to index progress/threads), before creating new ones
    for label in self.progress_bars_idx:
      label.grid_forget()
      label.destroy()
    self.progress_bars_idx.clear()

    # Disabled at once: the scan below may take a while
    self.run_button.config(state=tk.DISABLED)
    self.show_remaining_time_cb.state(["disabled"])  # This run uses the snapshot value
    self.cancel_button.config(state=tk.NORMAL)
    self.taskbar.start()
    self.update_status("Scanning source files...")

    # Find, count and queue all audio files in a background thread (ffprobe per file), so the
    # GUI stays responsive; on_scan_done() starts the workers on the main thread
    self.scanning = True
    self.scan_thread = threading.Thread(target=self.scan_files, name="Scan", daemon=True)
    self.scan_thread.start()
    self.start_gui_pump()


  #############################################################################
  def snapshot_settings(self):
    """Returns the current (validated) GUI settings as an immutable ProcessingSettings."""
    return ProcessingSettings(
      ffmpeg_path=str(self.ffmpeg_path.get()),
      tempo=float(self.tempo.get()),
      src_dir=self.resolve_path(self.src_dir.get().strip()),
      dst_dir=self.resolve_path(self.dst_dir.get().strip()),
      n_threads=int(self.n_threads.get()),
      overwrite_option=self.overwrite_options.get(),
      preset=self.preset_var.get(),
      custom_format=self.custom_format.get(),
      custom_mp3_quality=self.custom_mp3_quality.get(),
      custom_aac_bitrate=self.custom_aac_bitrate.get(),
      custom_sample_rate=self.custom_sample_rate.get(),
      custom_channels=self.custom_channels.get(),
      process_current_folder_only=bool(self.process_current_folder_var.get()),
      preserve_timestamps=bool(self.preserve_timestamps.get()),
      show_remaining_time=bool(self.show_remaining_time_var.get()),
      keep_cover_art=bool(self.keep_cover_art.get()),
    )


  #############################################################################
  def update_status(self, message, replace=False):
    """Updates the status text area."""
    self.status_text.config(state=tk.NORMAL)  # Enable editing
    if replace:
      self.status_text.delete(1.0, tk.END)
    self.status_text.insert(tk.END, message + "\n")
    self.status_text.see(tk.END)
    self.status_text.config(state=tk.DISABLED)  # Disable editing
#    self.master.update_idletasks()


  #############################################################################
  def finish_processing(self, calc_time=True):
    """Handles processing completion."""
    with self.finish_processing_lock:
      if self.processing_complete:
        return
      self.processing_complete = True
    #
    processing_time_str = ""
    if (calc_time == True):
      end_time = time.time()
      processing_time = end_time - self.start_time
      # Convert time in seconds to "XX min YY sec" string, e.g. 95 sec = "1 min 35 sec"
      if processing_time < 60:
        processing_time_str += f"{processing_time:.2f} sec"
      else:
        processing_time_str += f"{int(processing_time/60)} min {int(processing_time%60)} sec"
    else:
      processing_time = 0

    # Example msg: "3 Files Total: 1 processed, 1 Skipped, 1 Error. Compression ratio  3.95"
    # Add Total and Processed files
    msg = "Cancelled. " if self.cancel_requested else ""
    msg += f"{self.total_files} Files Total: {self.successfully_converted_files} Processed"
    # Add non-zero Skipped files
    if self.skipped_files:
      msg += f", {self.skipped_files} Skipped"
    # Add non-zero Error files
    if self.error_files:
      msg += f", {self.error_files} Errors"
    # Cancelled: stopped while converting or never started
    cancelled = self.total_files - self.successfully_converted_files - self.skipped_files - self.error_files
    if self.cancel_requested and cancelled > 0:
      msg += f", {cancelled} Cancelled"
    # Add Processing time
    if (processing_time != 0) and (self.skipped_files < self.total_files):
      msg += f" in {processing_time_str}."
    # Add Compression Ratio (successfully converted files only)
    if self.total_dst_sz:
      msg += f" Compression ratio {(self.total_src_sz / self.total_dst_sz):.2f}."

    # Display message
    self.update_status("\n" + msg)
    logging.info(msg)
    # Failed files, one line each with the reason (in name order)
    if self.failed_files:
      lines = [f"Failed files ({len(self.failed_files)}):"]
      lines += [f"  {path}: {reason}" for path, reason in sorted(self.failed_files)]
      self.update_status("\n".join(lines))
      logging.info("\n".join(lines))
    self.run_button.config(state=tk.NORMAL)
    self.cancel_button.config(state=tk.DISABLED)
    self.show_remaining_time_cb.state(["!disabled"])

    # 100% (cancelled: the overall bar keeps the progress reached, without a remaining time)
    if getattr(self, 'total_progress', None) is not None and self.cancel_requested:
      self.total_progress.set_info("")
    elif hasattr(self, 'total_progress'):
      total_progress_message = f"100%  {self.files_completed_attempt}/{self.total_files}"
      self.total_progress.set_progress(100)
      self.total_progress.set_display_text(total_progress_message)

    # Taskbar button: red at the progress reached after failures or Cancel; cleared after success
    if self.cancel_requested or self.error_files:
      if not self.cancel_requested:
        self.taskbar.set_value(100)
      self.taskbar.error()
    else:
      self.taskbar.clear()
      self.taskbar.flash()

    # Clear the threads list
    self.threads.clear()
    self.master.update_idletasks()


  #############################################################################
  def setup_logging(self, log_level='INFO'):
    """Sets up logging to a file (UTF-8: filenames often have non-ASCII characters)."""
    log_file = DFLT_LOG_FILE

    if log_level.upper() == 'DEBUG':
      logging.basicConfig(filename=log_file, encoding='utf-8', level=logging.DEBUG,
        format='%(asctime)s - %(levelname)s - %(message)s')
    else:  # INFO level
      logging.basicConfig(filename=log_file, encoding='utf-8', level=logging.INFO, format='%(message)s')

    # Add separator and timestamp to the log file
    with open(log_file, 'a', encoding='utf-8') as f:
      timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
      separator = f"\n\n==================== START OF LOG - {timestamp} ====================\n"
      f.write(separator)

    # Flush the log to ensure it's written
    for handler in logging.root.handlers:
      handler.flush()


  #############################################################################
  def validate_tempo(self, show_error=True):
    """Validates the tempo value; shows an error dialog for an invalid value if show_error is set."""
    try:
      tempo = float(self.tempo.get())
    except (tk.TclError, ValueError):  # DoubleVar.get() raises TclError for non-numeric/empty text
      msg = "Please enter a valid number for tempo."
    else:
      if 0 < tempo <= 2:
        return True
      msg = "Tempo must be greater than 0 and at most 2."
    if show_error:
      messagebox.showerror("Invalid Tempo", msg)
    return False


  #############################################################################
  def on_tempo_focusout(self, event):
    """Handles tempo entry focus out event, validating the input."""
    if not self.validate_tempo():
      self.tempo.set(DFLT_TEMPO)  # Reset to default if invalid


  #############################################################################
  def post_status(self, message, replace=False):
    """Queues a status message (any thread); process_gui_queue() shows it."""
    self.gui_queue.put(("status", message, replace))


  #############################################################################
  def post_bar(self, progress_bar, text=None, progress=None):
    """Queues a progress bar text/progress update (any thread)."""
    if text is not None:
      self.gui_queue.put(("text", progress_bar, text))
    if progress is not None:
      self.gui_queue.put(("progress", progress_bar, progress))


  #############################################################################
  def start_gui_pump(self):
    """Starts draining the GUI event queue on the main thread."""
    if self.gui_pump_id is None:
      self.gui_pump_id = self.master.after(GUI_PUMP_INTERVAL, self.process_gui_queue)


  #############################################################################
  def stop_gui_pump(self):
    """Stops the GUI event pump (main thread)."""
    if self.gui_pump_id is not None:
      try:
        self.master.after_cancel(self.gui_pump_id)
      except tk.TclError:
        pass
      self.gui_pump_id = None


  #############################################################################
  def process_gui_queue(self):
    """Main thread: applies the events posted by worker threads, then reschedules itself."""
    self.gui_pump_id = None
    if self.is_shutting_down:
      return
    file_done = False
    all_done = False
    try:
      while True:
        try:
          event = self.gui_queue.get_nowait()
        except queue.Empty:
          break
        kind = event[0]
        if kind == "status":
          self.update_status(event[1], replace=event[2])
        elif kind == "progress":
          event[1].set_progress(event[2])
        elif kind == "text":
          event[1].set_display_text(event[2])
        elif kind == "info":
          event[1].set_info(event[2])
        elif kind == "prepare":
          event[1].prepare_new_file(event[2])
        elif kind == "cancelled":
          event[1].set_cancelled(event[2])
        elif kind == "file_done":
          file_done = True
        elif kind == "worker_done":
          self.active_threads -= 1
          all_done = self.active_threads <= 0  # Events are FIFO: every earlier event was applied
        elif kind == "scan_done":
          if not self.on_scan_done(event[1]):
            return  # Nothing to process: finish_processing() already ran
      if not self.scanning:  # No total progress bar/totals while scanning
        self.update_total_progress(force=file_done)
      if all_done:
        self.finish_processing()
        return  # Nothing left to pump for this run
    except tk.TclError as e:
      logging.debug(f"GUI already closed, stopping GUI updates: {e}")
      return
    self.gui_pump_id = self.master.after(GUI_PUMP_INTERVAL, self.process_gui_queue)


  #############################################################################
  def kill_active_processes(self):
    """Terminates all active FFMPEG processes: all at once, then one bounded total wait."""
    with self.processes_lock:
      processes = list(self.active_processes)
      self.active_processes.clear()
      for process in processes:
        try:
          if process.poll() is None:  # Check if process is still running
            process.terminate()  # Try graceful termination first
        except Exception as e:
          logging.error(f"Error terminating process: {e}")
    # Wait outside the lock with one total timeout, kill the stragglers, wait (bounded) again
    def wait_all(procs):
      deadline = time.monotonic() + KILL_TIMEOUT
      still_running = []
      for process in procs:
        try:
          process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
          still_running.append(process)
        except Exception as e:
          logging.error(f"Error waiting for process: {e}")
      return still_running

    stragglers = wait_all(processes)
    for process in stragglers:
      try:
        process.kill()  # Force kill if termination takes too long
      except Exception as e:
        logging.error(f"Error killing process: {e}")
    if stragglers and wait_all(stragglers):
      logging.warning("Some ffmpeg processes did not exit after being killed")


###############################################################################
if __name__ == "__main__":
  root = tk.Tk()
  app = AudioProcessor(root)
  root.mainloop()
