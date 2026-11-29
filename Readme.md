# Audio Tempo Processor

A Python GUI application for audio files batch processssing, changing their tempo and compressing them to reduce file size (or converting them with other quality settings). The application uses FFmpeg (and FFprobe) for audio processing in multi-threading mode and supports multiple audio formats. It is most useful for processing podcasts and audiobooks.

![Audio Tempo Processor while processing: per-file and overall progress with remaining time](./docs/tempo.png)

## Features

- Change audio files tempo (with preserving the pitch)
- Batch processing with multi-threading support
- Encoding presets: **Preset1: High quality**, **Preset2: Compressed** (default) and **Preset3: Custom** (MP3 or M4B audiobook output, quality/bitrate, sample rate, mono) (see [Encoding Preset](#encoding-preset))
- Supports multiple audio formats (MP3, M4A, M4B, WAV, OGG, FLAC, AC3)
- Dynamic progress tracking for individual files and overall progress, based on processed time feedback from FFMPEG
- Remaining time for every file being converted and for the whole run (optional, see [Progress and remaining time](#progress-and-remaining-time))
- **Cancel** button: stops the run, keeps the finished files (see [Cancel](#cancel))
- List of the failed files with the reasons at the end of a run (see [Summary](#summary))
- Chapters (e.g. in M4B audiobooks) are kept and their times rescaled to the new tempo
- Optional keeping of the embedded cover art (on by default)
- Optional preserving of the original modification time
- Configurable file overwrite behavior (Skip/Overwrite/Rename)
- Optional processing of the current folder only (skipping subfolders)
- Unicode (e.g. Cyrillic) file names, also in the log file (UTF-8)
- Resizable window; its size and position (also maximized) are remembered between sessions
- Settings persistence between sessions (saves its configuration in config file)

## Requirements

- Python 3.x
- FFmpeg and FFprobe executables
- Python packages:
  - tkinter (usually comes with Python)
  - configparser

## Installation

1. Ensure Python 3.x is installed on your system
2. Download and install FFmpeg (with FFprobe)
3. Download `tempo.py` and run it

## Configuration

The application saves its configuration in `tempo_config.ini`. This file is always resolved relative to the directory where the script is located.

The configuration includes:
- **FFmpeg path**: This must be an **absolute path** to the FFmpeg executable. If there is no ffmpeg at this path, an ffmpeg found on the `PATH` (with ffprobe next to it) is used instead, and the status window says so.
- Last used input (source) and output (destination) directories
- Tempo value
- Number of processing threads
- Overwrite options
- Encoding preset and the Preset3: Custom options (`preset`, `custom_format`, `custom_mp3_quality`, `custom_aac_bitrate`, `custom_sample_rate`, `custom_channels`). An older config's `use_compression = true`/`false` is taken over as Preset2/Preset1
- Process current folder only preference
- Preserve original modification time preference
- Show remaining time preference
- Keep cover art preference (`keep_cover_art`)
- Window size and position (`window_geometry`) and whether it is maximized (`window_state`). If the saved position is on no monitor any more (e.g. a monitor was disconnected), the window opens at the default position with the saved size

The configuration is saved when the application is closed. To edit `tempo_config.ini` by hand (e.g. the FFmpeg path, which has no field in the window), close the application first; otherwise it writes its own values back when it closes.

## Usage

1. **Set FFmpeg path**: Provide the absolute path to your FFmpeg executable.
2. **Select Source/Destination Directories**:
   - Both **absolute** and **relative paths** are supported for source and destination directories.
   - Relative paths are resolved starting from the directory where the script itself is located.
   - The source folder must exist and a destination folder is required; it must differ from the source folder (source files are never overwritten). A destination inside the source folder is excluded from scanning.
3. Adjust tempo value (0-2, where 1 is normal speed)
4. Choose number of processing threads (1-16); the number of logical processors of the PC is shown next to it
5. Select file overwrite behavior:
   - Skip existing files
   - Overwrite existing files
   - Rename existing files
6. Select the Encoding Preset (and for Preset3: Custom its options); optionally enable "Keep cover art", "Preserve Original Modification Time" and "Show remaining time"
7. Click "Run" to start processing
8. Optionally click "Cancel" to stop the run (see [Cancel](#cancel))

The settings are taken when "Run" is clicked: changing them during a run affects the next run only ("Show remaining time" is locked until the run ends).

## Summary

When a run ends, the status window shows a summary line, e.g. `12 Files Total: 9 Processed, 1 Skipped, 2 Errors in 3 min 5 sec. Compression ratio 4.20.` If files failed, they are listed below it in name order, each with the reason (ffmpeg's error message or the application's own), e.g.:

```
Failed files (2):
  broken.mp3: ffprobe could not read the file
  sub\track 07.flac: ffmpeg exited with code 1: Invalid data found when processing input
```

Skipped and cancelled files are not listed. The summary and the list are also written to the log file.

## Progress and remaining time

Each thread has its own progress bar showing the file it converts; the overall progress bar shows the progress of the whole run (by audio duration) and the number of finished files.

With **Show remaining time** enabled (default), every progress bar shows the remaining time at its right edge: the time until that file is finished, and on the overall bar the time until the whole run is finished. The times are simple estimates from the conversion speed measured over the last few seconds:
- a file: its remaining audio / its own recent speed
- overall: once every file left is converting and shows its own time, the longest file time (with one file left, exactly its time); before that (files waiting, or a file that just started): all remaining audio / the recent speed of all files together (but at least the longest file time)

Speed changes are not predicted (e.g. files getting faster when other files finish, which depends on the CPU): the times follow them within a few seconds. A file's time appears about 3 seconds after it starts; the overall time, once shown, stays until the run is finished. The times change once a second and are rounded up: a file shows at least 0:01 until it is finished. With the option disabled, nothing is calculated.

## Cancel

The **Cancel** button (next to "Run") is enabled while processing. After confirmation:
- finished files are kept;
- files being converted are stopped and their unfinished outputs deleted (their progress bars turn red: "Cancelled: ...");
- waiting files are not started.

The summary line counts the cancelled files. A later run with "Skip existing files" continues with the files that were not finished. Closing the window during processing also stops the conversions and deletes their unfinished outputs (without asking).

![Audio Tempo Processor after Cancel: stopped files in red, finished files kept](./docs/tempo_cancelled.png)

## Processing Options

- **Tempo**: Value between 0 and 2
  - < 1: Slower playback
  - 1: Normal speed
  - \> 1: Faster playback
- **Threads**: 1-16 concurrent processing threads ("N Logical Processors" next to it shows how many the CPU can run at once)
- **Encoding Preset**: output format and quality (see [Encoding Preset](#encoding-preset))
- **Keep cover art**: If checked (default), an embedded cover picture (JPEG or PNG) is copied unchanged into the output. A real video stream is never kept
- **Process Current Folder Only**: If checked, subdirectories in the source folder are ignored
- **Preserve Original Modification Time**: If checked, each output file gets the modification time of its source file
- **Show remaining time**: If checked (default), the progress bars show the remaining time (see [Progress and remaining time](#progress-and-remaining-time))
- **Overwrite Options**:
  - Skip: Preserve existing files
  - Overwrite: Replace existing files
  - Rename: Add number suffix to new files

## Encoding Preset

| Preset | Output | ffmpeg encoding options |
|---|---|---|
| **Preset1: High quality** | MP3, LAME VBR ~190 kbps, source sample rate | `-codec:a libmp3lame -q:a 2` |
| **Preset2: Compressed** (default) | MP3, LAME VBR quality 7, 22050 Hz: small files for speech (podcasts, audiobooks) | `-codec:a libmp3lame -q:a 7 -ar 22050` |
| **Preset3: Custom** | the options shown next to the preset | see below |

Preset3: Custom options:
- **Format**: **MP3**, or **M4B** (AAC in an MP4 container; the audiobook format: players show the chapters and remember the position). The output files get the `.mp3` or `.m4b` extension
- **Quality** (MP3): LAME VBR quality `-q:a`, 0 (best, ~245 kbps) to 9 (smallest, ~65 kbps)
- **Bitrate** (M4B): AAC bitrate `-b:a`, 32k to 192k
- **Sample rate**: Keep (the source's), 44100, 22050 or 16000 Hz (`-ar`)
- **Channels**: Keep, or Mono (`-ac 1`): about half the size for speech

Chapters and the cover art are kept in both formats.

## FFMPEG parameters

The FFMPEG command used for **tempo** is the following (the encoding options of the preset are added after the input):
   ```
   # Cmd example: ffmpeg.exe -i i.mp3 -codec:a libmp3lame -q:a 7 -ar 22050 -filter:a atempo=1.8 -vn -hide_banner -loglevel error -stats o.mp3 -y
  ffmpeg_command = [
    str(self.ffmpeg_path.get()),
    "-i", src_file_path,  # input file
    "-filter:a", self.build_atempo_filter(self.tempo.get()),  # tempo audio filter
    "-vn",  # Disable video stream
    "-f", "mp3",  # Explicit format (the temporary output name does not end with .mp3); "ipod" for M4B
    dst_file_path + ".part",  # temporary output file
    "-y",  # Force overwrite output file
    # To minimize FFmpeg’s output and only show the line with progress updates
    "-hide_banner",
    "-loglevel", "error",
    "-stats",
  ]
  ```
ffmpeg writes into a temporary `<name>.mp3.part` (or `<name>.m4b.part`) file in the destination folder, which is renamed to `<name>.mp3` only when ffmpeg succeeds (exit code 0). A failed or interrupted conversion leaves no partial output behind, so "Skip existing files" never skips it on the next run.

**Chapters** keep their source times in ffmpeg's output, so with a tempo other than 1 they would no longer match the audio. The application therefore writes the chapters with their times divided by the tempo into a temporary FFMETADATA file and passes it to ffmpeg as a second input (`-i chapters.txt -map_metadata 0 -map_chapters 1`); the other metadata (title, artist, cover...) comes from the source. The temporary file is always removed.

With **Keep cover art**, a source with an embedded cover picture (an `attached_pic` stream, found by ffprobe during the scan) gets `-map 0:a:0 -map 0:<cover stream> -c:v copy` instead of `-vn`, so the picture is copied without re-encoding. Other pictures (e.g. WebP) and real video streams are dropped as before.

FFmpeg's `atempo` filter only accepts factors between 0.5 and 2.0, so tempos below 0.5 are built as a chain of `atempo` filters whose product is the requested tempo (e.g. 0.3 -> `atempo=0.5,atempo=0.6`).

## Logging

The application logs processing details and errors to `tempo.log` file ('INFO' or 'DEBUG' modes). The log file is written in UTF-8, so non-ASCII (e.g. Cyrillic) file names appear as they are.