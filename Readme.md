# Audio Tempo Processor

A Python GUI application for audio files batch processssing, changing their tempo with optional compression to reduce file size. The application uses FFmpeg (and FFprobe) for audio processing in multi-threading mode and supports multiple audio formats. It is most useful for processing podcasts and audiobooks.

![Audio Tempo Changer Screenshot](./docs/tempo.png)

## Features

- Change audio files tempo (with preserving the pitch)
- Batch processing with multi-threading support
- Optional audio compression
- Supports multiple audio formats (MP3, M4A, M4B, WAV, OGG, FLAC)
- Dynamic progress tracking for individual files and overall progress, based on processed time feedback from FFMPEG
- Configurable file overwrite behavior (Skip/Overwrite/Rename)
- Optional processing of the current folder only (skipping subfolders)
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
- **FFmpeg path**: This must be an **absolute path** to the FFmpeg executable.
- Last used input (source) and output (destination) directories
- Tempo value
- Number of processing threads
- Overwrite options
- Compression settings
- Process current folder only preference

## Usage

1. **Set FFmpeg path**: Provide the absolute path to your FFmpeg executable.
2. **Select Source/Destination Directories**:
   - Both **absolute** and **relative paths** are supported for source and destination directories.
   - Relative paths are resolved starting from the directory where the script itself is located.
   - The source folder must exist and a destination folder is required; it must differ from the source folder (source files are never overwritten). A destination inside the source folder is excluded from scanning.
3. Adjust tempo value (0-2, where 1 is normal speed)
4. Choose number of processing threads (1-DFLT_N_THREADS_MAX)
5. Select file overwrite behavior:
   - Skip existing files
   - Overwrite existing files
   - Rename existing files
6. Optionally enable compression
7. Click "Run" to start processing

## Processing Options

- **Tempo**: Value between 0 and 2
  - < 1: Slower playback
  - 1: Normal speed
  - \> 1: Faster playback
- **Threads**: 1-DFLT_N_THREADS_MAX concurrent processing threads
- **Compression**: Optional audio compression to reduce file size
- **Process Current Folder Only**: If checked, subdirectories in the source folder are ignored
- **Overwrite Options**:
  - Skip: Preserve existing files
  - Overwrite: Replace existing files
  - Rename: Add number suffix to new files

## FFMPEG parameters

The FFMPEG command used for **tempo (without compression)** is the following:
   ```
   # Cmd example: ffmpeg.exe -i i.mp3 -codec:a libmp3lame -q:a 7 -ar 22050 -filter:a atempo=1.8 -vn -hide_banner -loglevel error -stats o.mp3 -y
  ffmpeg_command = [
    str(self.ffmpeg_path.get()),
    "-i", src_file_path,  # input file
    "-filter:a", self.build_atempo_filter(self.tempo.get()),  # tempo audio filter
    "-vn",  # Disable video stream
    "-f", "mp3",  # Explicit format (the temporary output name does not end with .mp3)
    dst_file_path + ".part",  # temporary output file
    "-y",  # Force overwrite output file
    # To minimize FFmpeg’s output and only show the line with progress updates
    "-hide_banner",
    "-loglevel", "error",
    "-stats",
  ]
  ```
ffmpeg writes into a temporary `<name>.mp3.part` file in the destination folder, which is renamed to `<name>.mp3` only when ffmpeg succeeds (exit code 0). A failed or interrupted conversion leaves no partial `.mp3` behind, so "Skip existing files" never skips it on the next run.

FFmpeg's `atempo` filter only accepts factors between 0.5 and 2.0, so tempos below 0.5 are built as a chain of `atempo` filters whose product is the requested tempo (e.g. 0.3 -> `atempo=0.5,atempo=0.6`).

When **Compression** is enabled, additional parameters are added:
  ```
  # Compression cmd example: "codec:a libmp3lame -q:a 7 -ar 22050"
  # Full cmd example: ffmpeg.exe -i i.mp3 -codec:a libmp3lame -q:a 7 -ar 22050 -filter:a atempo=1.8 -vn -hide_banner -loglevel error -stats o.mp3 -y
  if self.use_compression_var.get():
    ffmpeg_compression_params = [
      "-codec:a", "libmp3lame",  # LAME (Lame Ain't an MP3 Encoder) MP3 encoder wrapper
      "-q:a", "7",  # quality setting for VBR
      "-ar", "22050"  # sample rate
    ]
    # Insert after "src_file_path" before "-filter:a"
  ```
## Logging

The application logs processing details and errors to `tempo.log` file ('INFO' or 'DEBUG' modes).