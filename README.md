
# lf-toolbox

A set of useful command-line tools for enhancing productivity.

## Features

- **tree**: Display a directory tree with optional depth/hidden skipping, plus a flexible batch file processor that imports your function from a sibling Python file.
- **youtube**: Download YouTube videos, audio, and subtitles, or display video metadata.
- **clock**: Full-screen seven-segment terminal clock with stopwatch and countdown.
- **cheque**: Convert HKD amounts (supports cents) to formal HK cheque wording in Traditional Chinese and English.
- **compress**: Compress PDF files with Ghostscript and videos to smaller MP4 files with FFmpeg.
- **plot**: Plot CSV data with pyqtgraph subplots.
- **note**: Create, organize, list, and open timestamped Markdown notes.
- **coffee**: On macOS, keep the Mac awake for the whole `lf coffee` session, whether or not a local Cursor agent is busy.

## Installation

Install from PyPI (recommended):
```sh
pipx install lf-toolbox
```

Or via pip:
```sh
pip install lf-toolbox
```

Install from GitHub:
```sh
pip install "git+https://github.com/o0fung/toolbox.git"
```

For local development:
```sh
git clone https://github.com/o0fung/toolbox.git
cd toolbox
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e ".[dev]"
```

## Upgrade

Upgrade a pipx install:
```sh
pipx upgrade lf-toolbox
```

Upgrade a pip install:
```sh
pip install -U lf-toolbox
```

Upgrade from GitHub:
```sh
pip install -U "git+https://github.com/o0fung/toolbox.git"
```

If pip says it's already satisfied or the version hasn't changed, force a reinstall:
```sh
pip install -U --force-reinstall "git+https://github.com/o0fung/toolbox.git"
```

## Publish to PyPI

See `RELEASING.md` for the Git tag -> GitHub Actions -> PyPI publish checklist.

## Usage

Run the installed CLI:
```sh
lf --help
```

Or run via Python entry point in this repo:
```sh
python cli.py [COMMAND] [OPTIONS]
```


---

## 🚩 tree

Display a directory tree.

**Usage:**
```sh
python cli.py tree show PATH [--depth DEPTH] [--skip-hidden]
```

- `PATH`: Root directory to display.
- `--depth`, `-d`: Maximum depth to display (default: unlimited).
- `--skip-hidden`, `-s`: Skip hidden files and directories.

### Batch file processor

Import and execute a function from a Python module located in the same folder as the target file/folder. The function will be called for each discovered file.

Usage:
```sh
# Installed entrypoint
lf tree work PATH [-d DEPTH] [--skip-hidden] [-m MODULE] [-f FUNC]

# From the repo
python cli.py tree work PATH [-d DEPTH] [--skip-hidden] [-m MODULE] [-f FUNC]
```

Options:
- `PATH` (required): A file or a directory. If a directory, items are processed up to the specified depth.
- `-d, --depth` (default: 1): Maximum depth when displaying/processing.
- `-s, --skip-hidden`: Skip hidden/special files (dot- or underscore-prefixed).
- `-m, --module` (default: `_script`): Python module name (without `.py`) in the same folder as `PATH` to import.
- `-f, --func` (default: `_test`): Function name to call inside the module. It should accept a single `filepath: str` argument. If the function returns a non-None string, it will be shown on that file’s line.

Behavior niceties:
- If the module file doesn’t exist, a template is copied from `tools/_script.py` to help you start quickly.
- If the function doesn’t exist in the module, a stub will be appended automatically so you can fill it in.

Example stub and runs:
```py
# In the same folder as your files, create _script.py with:
from pathlib import Path

def _test(filepath: str):
	p = Path(filepath)
	if p.suffix.lower() == ".txt":
		new = p.with_name(p.stem + "_bak" + p.suffix)
		p.rename(new)
		return f"Renamed: {p.name} -> {new.name}"
```

```sh
# Rename .txt files in a folder (depth 1)
lf tree work ~/docs -m _script -f _test

# Show tree only
lf tree show ~/docs -d 2 -s
```

---

## 🚩 youtube

Download YouTube content, list formats, or show metadata (powered by `yt-dlp`).

**Basic Usage:**
```sh
python cli.py youtube URL [options]
```

If no download-related flags are given, metadata only is displayed.

**Common Flags:**
- `URL` (positional): YouTube video URL.
- `--video`, `-v`: Download best video (mp4-preferred) with audio using smart fallback formats.
- `--audio`, `-a`: Download best audio and convert to mp3 (192 kbps) via ffmpeg.
- `--subtitle`, `-s`: Download English subtitles (manual + auto). Use with other modes or alone (metadata + subs).
- `--list`: List all available formats (no download) in a compact table.
- `--fmt FORMAT_EXPR`: Explicit yt-dlp format selector (e.g. `251`, `137+251`, `bestvideo[height<=720]+bestaudio/best`). Overrides `-v/-a` logic.
- `--out DIR`: Output directory (default: `~/Desktop`). Created if missing.

**Format Fallback Logic (when using `-v` without `--fmt`):**
1. `bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]`
2. `bestvideo*+bestaudio*/bestvideo+bestaudio`
3. `best`

Each failed attempt logs a warning and moves to the next expression. On total failure you'll be prompted to run `--list` and choose a format via `--fmt`.

**Examples:**
```sh
# Show metadata only
python cli.py youtube https://www.youtube.com/watch?v=ID

# List formats
python cli.py youtube https://www.youtube.com/watch?v=ID --list

# Download best mp4 (auto fallback) to Desktop
python cli.py youtube https://www.youtube.com/watch?v=ID -v

# Download audio only as mp3 to a custom folder
python cli.py youtube https://www.youtube.com/watch?v=ID -a --out ~/Media/audio

# Download subtitles only (no media)
python cli.py youtube https://www.youtube.com/watch?v=ID -s

# Explicit format combine 1080p video (137) + opus audio (251)
python cli.py youtube https://www.youtube.com/watch?v=ID --fmt 137+251 --out ./downloads

# Constrain height (yt-dlp expression)
python cli.py youtube https://www.youtube.com/watch?v=ID --fmt "bestvideo[height<=720]+bestaudio/best[height<=720]"
```

**Notes:**
- Filenames are the video title; adjust or sanitize as needed manually for now.
- Subtitles default language: English (`--subtitle` enables both manual + auto if available).
- Use `--fmt` for full control; all yt-dlp format selectors are supported.
- Output directory is echoed at start: `[info] Output directory: /path/...`
- When all format attempts fail you will see a hint to run `--list`.
- Video/audio flows may require system FFmpeg tools (`ffmpeg`, `ffprobe`):
  - macOS: `brew install ffmpeg`
  - Ubuntu/Debian: `sudo apt install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg`
- Missing `ffmpeg`/`ffprobe` can trigger an interactive install prompt (`y/N`) using an available package manager (e.g. brew/apt/dnf/yum/pacman/zypper/winget/choco).
- If Python `yt-dlp` module is missing, an interactive install prompt is also available.

---

## 🚩 clock

Full-screen digital clock rendered with block characters using Rich. Updates every second.

**Usage:**
```sh
# Clock (from the repo)
python cli.py clock [-c COLOR] [-s SIZE]

# Stopwatch (counts up)
python cli.py clock timer [-c COLOR] [-s SIZE]

# Countdown (flexible input)
#   S           -> seconds
#   H M         -> hours minutes
#   H M S       -> hours minutes seconds
# Non-digit separators like spaces, ':', ',', '/' are accepted.
python cli.py clock countdown 45			// 45 seconds
python cli.py clock countdown 1 10		// 1 minute 10 seconds
python cli.py clock countdown 1 0 1		// 1 hour and 1 second
python cli.py clock countdown 2:15:00 -s xlarge -c magenta		// 2 hours 15 minutes

# Mixed option placement (supported)
python cli.py clock -s large countdown 1 10 -c magenta
python cli.py clock countdown 1 10 -c magenta -s large
```

- Press `Ctrl+C` to quit.

Options:
- `--color`, `-c`: Rich color style for digits (e.g., cyan, magenta, "#00ff00").
- `--size`, `-s`: Size preset. One of: `small`, `medium`, `large`, `xlarge`, `xxlarge`, `xxxlarge`.

Notes:
- When running `clock` without a subcommand, the live clock UI starts.
- When running a subcommand (`timer`, `countdown`), the clock UI callback does not run.
- The countdown holds at `00:00:00` until you press `Ctrl+C`.
- For `clock`, place parent options before the subcommand; options after the subcommand are treated as subcommand options.

---

## 🚩 cheque

Render HKD amounts (dollars + optional cents) as formal wording for Hong Kong cheques in both Traditional Chinese and English.

Usage:
```sh
# From the repo
python cli.py cheque AMOUNT
```

- `AMOUNT`: Non-negative numeric amount with up to 2 decimal places. Examples: `0`, `10`, `1234567`, `123.45`, `0.05`.

Output format:
- Chinese:
	- cents is zero: `中文：港幣<FINANCIAL_UPPERCASE>元正`
	- cents exists: `中文：港幣<FINANCIAL_UPPERCASE>元<角分>`
- English: `English: Hong Kong Dollars <words> only`

Rules implemented:
- Chinese uses financial uppercase numerals (壹貳叁肆伍陸柒捌玖零) with units: 仟佰拾 within each group and 萬/億/兆 across groups.
- Inserts a single `零` where a unit gap is present (e.g., 1001 -> 壹仟零壹；1000001 -> 壹佰萬零壹)。
- Chinese cents are rendered with `角`/`分` (e.g., `0.05` -> `零伍分`).
- English follows British/HK style:
	- Uses "and" within hundreds (e.g., one hundred and two).
	- Uses "and" between the last group (<100) and a higher group (e.g., one thousand and ten).
	- Hyphenates 21–99 (e.g., twenty-one).
	- Cents are rendered in words (e.g., `123.45` -> `... and forty-five cents only`).

Examples:
```text
python cli.py cheque 0
中文：港幣零元正
English: Hong Kong Dollars Zero only

python cli.py cheque 1001
中文：港幣壹仟零壹元正
English: Hong Kong Dollars One thousand and one only

python cli.py cheque 1000001
中文：港幣壹佰萬零壹元正
English: Hong Kong Dollars One million and one only

python cli.py cheque 120034
中文：港幣壹拾貳萬零叁拾肆元正
English: Hong Kong Dollars One hundred and twenty thousand and thirty-four only

python cli.py cheque 123.45
中文：港幣壹佰貳拾叁元肆角伍分
English: Hong Kong Dollars One hundred and twenty-three and forty-five cents only

python cli.py cheque 0.05
中文：港幣零元零伍分
English: Hong Kong Dollars Zero and five cents only
```

Notes:
- Extend English scales beyond trillion by editing `tools/cheque.py` if needed.

---

## 🚩 compress

Compress files. PDFs use Ghostscript quality presets; videos use FFmpeg to produce smaller H.264/AAC MP4 files.

Usage:
```sh
# From the repo
python cli.py compress pdf INPUT.pdf [options]
python cli.py compress video INPUT.mov [options]

# Installed entrypoint
lf compress pdf INPUT.pdf [options]
lf compress video INPUT.mov [options]
```

PDF options:
- `INPUT.pdf` (required): Source PDF file path.
- `-o, --out PATH`: Output PDF path. Default is `<input_stem>_compressed.pdf` in the same folder.
- `-q, --quality`: Compression profile. One of: `screen`, `ebook` (default), `printer`, `prepress`, `default`.

Video options:
- `INPUT.mov` / video path (required): Source video file path.
- `-o, --out PATH`: Output MP4 path. Default is `<input_stem>_compressed.mp4` in the same folder.
- `-w, --width`: Output width in pixels. Default: `1280`; height is calculated automatically.
- `--crf`: x264 quality factor from `0` to `51`. Default: `28`; higher means smaller file and lower quality.
- `-p, --preset`: x264 preset. Default: `slow`.
- `--overwrite`: Allow replacing an existing output file.

Examples:
```sh
# Default PDF profile (ebook)
lf compress pdf ~/Desktop/report.pdf

# Stronger compression for on-screen reading
lf compress pdf ~/Desktop/report.pdf -q screen

# Keep higher print quality and choose output path
lf compress pdf ~/Desktop/report.pdf -q printer -o ~/Desktop/report_print.pdf

# Compress a large MOV to a smaller MP4
lf compress video ~/Desktop/input.mov

# Equivalent to: ffmpeg -i input.mov -vf scale=1280:-2 -c:v libx264 -crf 28 -preset slow -c:a aac output.mp4
lf compress video ~/Desktop/input.mov -o ~/Desktop/output.mp4

# Smaller video file with lower quality
lf compress video ~/Desktop/input.mov --crf 32

# Option after positional (equivalent)
lf compress pdf ~/Desktop/report.pdf -q printer
lf compress video ~/Desktop/input.mov --crf 30
```

Notes:
- Requires Ghostscript (`gs`) installed and available on PATH.
- macOS install: `brew install ghostscript`
- Missing `gs` can trigger an interactive install prompt (`y/N`) using an available package manager (e.g. brew/apt/dnf/yum/pacman/zypper/winget/choco).
- Video compression requires FFmpeg (`ffmpeg`) installed and available on PATH.
- macOS install: `brew install ffmpeg`
- Missing `ffmpeg` can trigger the same interactive install prompt flow.
- Output path must be different from input path.
- Compression ratio depends on source content (embedded images/fonts/compression).
- Video output is always MP4. The scaler uses `-2` for height so FFmpeg keeps the aspect ratio while choosing an even H.264-compatible height.

---

## 🚩 plot

**Usage:**
```sh
# From the repo
python cli.py plot [FILE] [options]

# Installed entrypoint
lf plot [FILE] [options]
```

**Key Options:**
- `FILE` (required for plotting): CSV/TSV file path. Not required for `--config-show`, or for `--config` with no plotting.
- `-d, --delimiter DELIM`: Force delimiter (auto-sniff if omitted across , \t ; | space).
- `-c, --config [PROFILE]`: Load a plot config profile from `~/.config/lf-toolbox/plot.defaults.json`. Omitting `PROFILE` uses `default`. Explicit CLI flags override config values.
- `--config-show`: Create/open `~/.config/lf-toolbox/plot.defaults.json` in your editor (or system opener) and exit.
- `-t, --title TEXT`: Window title.
- `-x, --xcol NAME|INDEX`: Column to use as X axis (time-like, numeric, or fallback to row indices). Default: first column.
- `-s, --scale FLOAT`: Multiply plotted X values by this factor (default `1.0`). Useful for converting frame/sample index to time (numeric/index x-axis only).
- `-y, --ycols COLS`: Comma-separated Y columns (names, indices, or inclusive index ranges such as `5-10`). Spaces around commas are ignored. Default: all numeric except the chosen x column.
- `--xlim start,end`: Scaled x-value slice (inclusive) before plotting. Accepts comma or colon: `--xlim 10,20` or `--xlim 10:20`. Empty start/end allowed (`,20` or `10,`).
- `-e, --export`: Export a high‑resolution PNG (ImageExporter; independent of window size) next to the CSV (same basename) and exit. Env overrides: `PLOT_EXPORT_WIDTH`, `PLOT_EXPORT_PER_PLOT`.
- `-w, --weight FLOAT`: Width/size control (in pixels, default 1.0). In line mode it sets line width; in `--points-only` mode it sets marker size and marker outline width.
- `-o, --out-path PATH`: Output PNG path or directory (implies `--export` if not explicitly provided). If a directory or ends with a path separator, the file name `<csv_basename>.png` is used. `.png` extension appended if missing.

**Config file (`--config [PROFILE]`)**
- Config root is a JSON object whose keys are profile names. `-c` uses the `default` profile; `-c imu` uses the `imu` profile.
- Each profile supports: `delimiter`, `title`, `scale`, `export`, `out_path`, `xcol`, `ycols`, `xlim`, `weight`, `points_only`.
- `xcol` accepts string or integer.
- `ycols` accepts either a comma-separated string (`"2,3,5-10,20-21"`) or a list (`[2, 3, "5-10", "20-21"]`). Ranges use the same rules as `-y`.
- Precedence: explicit CLI flags always win over config values.
- Config path is fixed: `~/.config/lf-toolbox/plot.defaults.json`.
- `--config-show` creates the file if missing, opens it for editing, then exits.
- `--config` without `FILE` also opens the config file and exits.
- Old flat config files are migrated automatically to `{ "default": { ...old options... } }` with a timestamped `.bak` backup next to the original file.

**Automatic X-axis detection:**
1. If selected x column parses as (mostly) datetimes or epoch seconds/milliseconds -> time axis (DateAxisItem).
2. Else if (mostly) numeric -> numeric index using the column’s values.
3. Else -> simple row index (0..N-1).

**Y column selection:**
- Columns with ≥ ~60% numeric entries qualify automatically (unless overridden with `--ycols`).
- `--ycols` and config `ycols` accept names, zero-based indices, and inclusive index ranges. `5-10` selects columns 5 through 10. `10-5` selects the same columns from 10 down to 5. A name that contains a hyphen (for example `acc-x`) is still looked up as a name.
- Indices outside the file are skipped with one warning for that range. The chosen x column inside a range is skipped.
- Non-numeric cells become gaps (NaN) in the plot.

**X-value trimming (`--xlim`):**
- Applied to plotted x-axis values after `--scale` is applied.
- Inclusive range filter: keep points where `xmin <= x <= xmax`.
- If bounds exceed real data extents, they are clamped to available x min/max.
- Example: with `-s 0.02`, `--xlim 27200,27500` clamps to data bounds when needed.
- `--xlim ,20` keeps data from min x through 20; `--xlim 10,` keeps 10 through max x.

**White Theme:**
- Background forced to white; axes/text black; subtle grid (alpha 0.15).
- Exported PNG uses the same theme.

**Examples:**
```sh
# Quick auto plot
lf plot ~/data/sensors.csv

# Tab-delimited with custom title
lf plot ~/data/log.tsv -d $'\t' -t "Device Log"

# Explicit x column by name and selected y columns
lf plot data.csv -x timestamp -y temperature,pressure,3

# Indices and inclusive ranges (spaces are fine)
lf plot data.csv -y "2,3,5-10, 11,  20-21"

# Restrict to x values 200..300 (after scaling, if -s is used)
lf plot data.csv --xlim 200,300

# Option before positional
lf plot --xlim 200,300 data.csv

# Option after positional (equivalent)
lf plot data.csv --xlim 200,300

# Convert frame_id to seconds at 50 Hz (period = 0.02 s)
lf plot data.csv -x frame_id -s 0.02 -y acc_x,acc_y,acc_z

# First-time setup: create/open config, then edit and rerun
lf plot --config-show

# Quick edit flow (also opens config and exits)
lf plot --config

# Reuse the default profile from fixed config path
lf plot data.csv --config

# Reuse a named profile
lf plot data.csv --config imu

# Override one config value for a specific run
lf plot data.csv --config imu -x 6

# Export a high-res PNG (no GUI)
lf plot data.csv -y acc_x,acc_y,acc_z -e

# Export to a specific file path (auto-enables export mode)
lf plot data.csv -o ~/Desktop/plots/session1.png

# Custom export size via environment
PLOT_EXPORT_WIDTH=3000 PLOT_EXPORT_PER_PLOT=250 lf plot data.csv -e

# Thicker lines for visibility
lf plot data.csv -y acc_x,acc_y,acc_z -w 2.5

# Smaller points in points-only mode (weight controls marker size)
lf plot data.csv --points-only -w 1
```

Example `~/.config/lf-toolbox/plot.defaults.json`:
```json
{
  "default": {
    "xcol": 6,
    "ycols": ["20-25", 11, 12, 14, 9, 10, 15, 16],
    "scale": 0.02
  },
  "imu": {
    "xcol": "frame_id",
    "ycols": ["acc_x", "acc_y", "acc_z"],
    "scale": 0.02,
    "points_only": true
  }
}
```

**Console Output Summary:** (example)
```text
Loaded 6000 rows, 18 columns from: data.csv
Using x-axis: index (column: time[0])
Y subplots: (6 / 17)
Selected channels (6): acc_x[3], acc_y[4], acc_z[5], gyr_x[6], gyr_y[7], gyr_z[8]
Unselected channels (11): temp[9], pressure[10], battery[11], state[12], ...
Data points (x): [20,30] (501 / 6000 points selected)
--xlim [20,99] clamped to data range [20,30]
Saved PNG: data.png (width=2400px, plots=6, line-width=2.5)
```
Notes:
- Channel indices in brackets are zero-based column positions from the original CSV.
- Unselected list excludes the chosen x-axis column.
- When no trimming is applied you will see `(full dataset)` instead of a selected fraction.

**Requirements:**
- Desktop GUI environment (macOS, Windows, Linux with X11/Wayland).
- Dependencies: `PyQt6`, `pyqtgraph` (plus optional `python-dateutil` for richer date parsing).

**Keyboard Shortcuts (interactive mode):**
- `Esc`: Close the window and exit.

**Other Behaviors:**
- Supplying `--out-path` without `--export` prints a note and performs an export (no interactive session).
- Rows with non-numeric Y values render gaps (NaN) in lines instead of aborting.

**Planned (possible future additions):** trimmed-segment CSV export, interactive ROI selection, overlay/legend mode, optional scaled vector/SVG export.

---

## 🚩 note

Create and manage timestamped Markdown notes under `~/Documents/notes`.

**Usage:**
```sh
# Create a note in the main notes folder
lf note --new "Project ideas"

# Create a categorized note; missing subfolders are created automatically
lf note --new "API decision" -f work/backend

# Show this folder only: subfolders and notes (also the default)
lf note
lf note -f work

# Show every level
lf note -l
lf note -l -f work

# Open by exact relative path, filename, or unique partial match
lf note api-decision
lf note work/backend/20260725-160000_api-decision.md

# Open a notes folder in Finder or the platform file manager
lf note --open
lf note --open -f work

# Open the folder URL in the default web browser
lf note -b

# Print the tree and open the same subfolder in Finder
lf note -l --open -f work

# Print the tree and open the same subfolder in the web browser
lf note -l -b -f work

# Create/open the configuration file
lf note -c
```

New filenames follow `YYYYmmdd-HHMMSS_<normalized-title>.md`. For example:
```text
20260725-160000_project-ideas.md
```

The original title is written as the Markdown heading. Filename characters are normalized for portability across macOS, Linux, and Windows. If the same title is created within one second, a numeric suffix prevents overwriting.

`lf note` prints one level of the selected folder (`~/Documents/notes/`, or `~/Documents/notes/work/` with `-f work`). `lf note -l` prints every level. Timestamped notes are shown by title, without the datetime prefix or `.md`:

```text
~/Documents/notes/
├── personal/
├── work/
└── inbox-note
```

In a terminal the root path is bold, a subfolder is bold cyan and ends with `/`, and a note title is green. Tree lines stay in the normal tree color. Piped output keeps the same text without color. Folders are alphabetical and notes inside a folder are newest first. Other files, such as `.txt`, are hidden. Empty subfolders are shown. If two notes in the same folder shorten to the same title, those rows also show the date in dim text (`api-review  2026-07-25`). If that date is shared too, they show the time (`api-review  2026-07-26 16:00:00`). A note that does not use the timestamp prefix keeps its filename. An existing folder with no subfolders and no notes prints the folder path and `No notes found.` A missing main notes folder is not created. A directory symlink is shown as a folder and is not opened, so a link loop cannot recurse forever.

**Options:**
- `-c, --config`: Create/open `~/.config/lf-toolbox/note.defaults.json` and exit.
- `-l, --list`: List every level of folders and notes. Without this flag, `lf note` shows only the selected folder. It may be combined with `--open` or `--browse`.
- `-o, --open`: Open the selected notes folder in Finder, Explorer, or the system file manager. A missing folder is created. It may be combined with `--list`.
- `-b, --browse`: Open the selected notes folder as a `file://` URL in the default web browser. It may be combined with `--list`.
- `-n, --new TITLE`: Create and open a new timestamped note.
- `-f, --subfolder PATH`: Restrict creation, listing, opening, or browsing to a relative subfolder.

Positional text opens an exact or uniquely matching existing note, including a note inside a subfolder. With no positional text or action, `note` prints one level of the selected folder and does not create a missing folder. `lf note --open` opens that folder in Finder or the platform file manager. Explicit `--browse` uses the default web browser. `--open` and `--browse` are separate actions, and neither accepts a note name. Subfolders are ordinary filesystem folders and are created automatically when opening, browsing, or creating. They may be moved or renamed in Finder or another file manager; recursive listing and matching discover the current structure without an index or database. Absolute paths and parent traversal (`..`) are rejected for `--subfolder`. Ambiguous matches still list the full timestamped path.

The configuration is loaded automatically whenever `note` runs:
```json
{
  "notes_dir": "~/Documents/notes",
  "editor": null,
  "browser": null,
  "add_title_heading": true
}
```

Editor selection uses the configured `editor`, then `VISUAL`, then `EDITOR`. The platform fallback is Nano on macOS, Nano or Vi on Linux, and Notepad on Windows. Editor commands may include arguments, such as `"code --wait"`.

The `browser` setting is an optional command template for `--browse`; `%s` is required and is replaced with the selected folder’s `file://` URL. Common settings are:

- System default: `"browser": null`
- macOS Chrome: `"browser": "open -a \"Google Chrome\" %s"`
- Windows Chrome: `"browser": "cmd /c start chrome %s"`
- Windows Edge: `"browser": "cmd /c start msedge %s"`
- Linux Chrome: `"browser": "google-chrome %s"`
- Linux Firefox: `"browser": "firefox %s"`

---

## 🚩 coffee

Keep a Mac awake for the whole `lf coffee` session, including with the lid closed. A local Cursor agent is shown on the status line and does not decide the hold. The screen may still sleep. The hold ends when you quit coffee, and on battery when `--ac-only` is set. Cloud agents are ignored on the status line.

Foreground is the default so the terminal shows the session. After the password, one line says the session started. While the lid is open, coffee takes the sleep hold and does not add a log line for that. A foreground terminal keeps one status line at the bottom (`lid open · idle · hold on`) and rewrites it on each poll. A real line is printed when the lid closes and when that closed-lid decision changes. Dark wakes are kept until you open the lid, or wake the Mac from the keyboard, trackpad, or power button; then one line covers the whole stretch (`--verbose` also prints every sleep cycle, every agent and hold change, and every poll). A background run and a pipe stay append-only: they get the session line, the lid line, and the catch-up, not the rewriting row.

```text
2026-11-07 07:44:40  lid closed; no external display, so this is not clamshell; 1 local agent busy; sleep hold on; Wi-Fi on
2026-11-07 07:44:40    Fix cache (id abc, workspace ~/src/api)
2026-11-07 07:51:02  lid closed; no external display, so this is not clamshell; no local agent busy; sleep hold on; Wi-Fi on
2026-11-07 08:05:16  stopping; releasing sleep hold
2026-11-07 08:05:16  hold off (Amphetamine session ended)
```

An external display, power, and an external keyboard and mouse is Apple's clamshell mode. The lid line then says `clamshell (external display connected)`. Without the display, closing the lid is not clamshell. Coffee keeps the sleep hold and, while that hold is on, turns the Wi-Fi radio back on if macOS powered it off. `Wi-Fi still down; agent is not finished` means the radio is on with no route, or it would not stay on. The antennas are in the display, so a shut lid can still be too weak to hold a connection.

If Amphetamine is missing or not ready for a closed lid, startup is two lines and then the password. After the password is accepted, one line says the session started. The same line is printed when no password is needed. The checkbox steps stay on `lf coffee setup` and `lf coffee status`. `--verbose` prints them after the password.

```text
2026-11-07 07:43:01  coffee · pmset · idle 120s · poll 20s
2026-11-07 07:43:01  Amphetamine is not installed. Password once for this run.
Password:
2026-11-07 07:43:08  coffee session started
lid open · idle · hold on
```

```sh
lf coffee
lf coffee --idle-seconds 90 --poll-seconds 15
lf coffee --pmset
lf coffee --ac-only
lf coffee --dry-run
lf coffee --verbose
lf coffee setup
lf coffee status
lf coffee stop
lf coffee start
lf coffee restart
lf coffee enable
lf coffee disable
```

`lf coffee` on its own is still the live session. It does not install a login agent. `lf coffee enable` installs one for your user and starts coffee on the next graphical login. `lf coffee start` starts it now. `lf coffee stop` releases the sleep hold and leaves it down until `lf coffee start` or the next login. `lf coffee restart` stops it and starts it again when Amphetamine is ready. If that check fails, the current session keeps running. `lf coffee disable` skips the next login and leaves the current session running. `lf coffee status` prints whether that agent is loaded and enabled, the current hold, and the last log lines.

The agent does not ask for a password. It needs Amphetamine set up once: `lf coffee setup`, then uncheck **Allow system sleep when display is closed** and quit Amphetamine so the preference is saved. A foreground `lf coffee` in a terminal can still type the pmset password once when Amphetamine is not ready.

Lid state comes from IORegistry `AppleClamshellState` (`Yes` means closed). That sensor is best-effort: desktops and some VMs do not expose it, and the line says so. A closed lid names clamshell or not, how many local agents are busy, and Wi-Fi. Closing the lid is not itself system sleep. An external display is detected from `system_profiler` connection types other than `Internal`.

`hold off` means coffee stopped blocking sleep. The Mac may still be awake. While the lid is open that change is only the status line, not a log row. System sleep is one later line, printed when you are looking again: the lid opens, or the wake cause is the keyboard, trackpad, or power button. Until then, dark wakes and maintenance Wake rows (including a Wake row whose text is still `DarkWake from Deep Idle`) stay in a running total. That catch-up line counts every Sleep, Wake, and DarkWake from `pmset -g log` across the whole stretch, so several cycles are not shown as one short sleep. A wake from before `lf coffee` started is not printed. If the power log cannot be read, the line says the Mac was unavailable for about that long and does not invent a sleep start. `hold was on` on that line means the Mac slept while coffee still held sleep; it waits for the catch-up instead of printing during the night. Quitting with Ctrl+C prints a pending total before `stopping`. `lf coffee status` repeats the latest lid line and that running total. Keywords such as `hold on`, `lid closed`, and `Wi-Fi still down` are colored on a terminal.

**Backends**

- `--pmset` is zero-setup. It does not need Amphetamine. coffee runs `sudo pmset -a disablesleep 1` and says that this path was requested.
- Amphetamine, when `/Applications/Amphetamine.app` (or `~/Applications/Amphetamine.app`) is installed **and** Session Defaults are saved with **Allow system sleep when display is closed** unchecked. coffee reads that preference (`Allow Closed-Display Sleep` = false) and never writes it. The session allows display sleep (the screen may go black). Amphetamine's scripting API cannot toggle the checkbox.
- Otherwise coffee uses pmset and says so in one line before the password. `lf coffee status` and `lf coffee setup` still print the checkbox steps. The first foreground start also opens the App Store page, or Amphetamine if it is installed but the checkbox is still on. Later starts do not open the page again. `lf coffee setup` opens it on demand (`mas open` when the `mas` CLI is installed, otherwise the public App Store URL; the app itself when it is already installed).
- The password is once per run. coffee runs `sudo -v`, then a root helper applies `pmset -a disablesleep`. The helper stays root, so a later sleep does not ask again. `sudo lf coffee` does not ask a second time; Cursor files and the state directory still come from the user who invoked sudo. The previous value is restored on normal exit, Ctrl+C / SIGTERM, and if the coffee process dies. If both the daemon and the helper are killed, the next `lf coffee` clears a leftover `disablesleep`. `caffeinate` is not used; it does not keep the Mac awake with the lid closed.

Battery holds sleep by default, including when the power source cannot be read. The battery can run down for the whole session, including with the lid closed and with no local agent busy. `lf coffee --ac-only` requires AC power and does not hold sleep on battery. `--allow-battery` is the same as the default. `--idle-seconds` only changes when the status line calls an agent idle.

**Detection** is heuristic. There is no Cursor API for "the agent is generating". coffee watches:

- `~/.cursor/projects/<project>/agent-transcripts/**/*.jsonl` (local IDE and cursor-agent transcripts, including subagents)
- `~/.cursor/chats/<hash>/<id>/store.db` (local cursor-agent store)
- `~/Library/Application Support/Cursor/User/globalStorage/state.vscdb` `composerHeaders` table (older Cursor builds: `ItemTable` key `composer.composerHeaders`) and `composerData:<id>`

Each status line leads with the chat title from the composer header. When that title is missing, the line uses about the first 80 characters of the first user message, so a session is not shown as only its id. A fresh transcript counts as busy. A local run also stays busy while `unfinishedRunAt` is set and the newest of the conversation checkpoint, `lastUpdatedAt`, and that run stamp is inside 30 minutes, including through a quiet stretch with no new transcript writes. That includes plan mode before the plan is handed over. `status: generating` still counts. A transcript whose last record is an error `turn_ended` (a failed model connection) stays busy for that same 30 minutes, including when a pending plan is also set, because Cursor retries without writing the file. A bare `turn_ended` between steps does not. Plan approval, `hasPendingPlan`, a blocking question, `CreatePlan`, `AskQuestion`, and phrases such as "waiting for you to execute" count the session as idle on the status line immediately when the turn did not end in that error. They do not release the sleep hold. A transcript with no unfinished run and no error ending counts as idle after `--idle-seconds` (default 120) without local agent output. An unfinished run is not cleared by that quiet period. Composer rows tagged as background/cloud agents are ignored. A `generating` status, an unfinished run, or an error ending that never updates again is ignored after 30 minutes.

---

## Project Structure

```
cli.py          # Main CLI entry point
tools/
	_cli_common.py # Shared Typer app factory
	_deps.py      # Runtime dependency install prompts
	_cli_output.py # Shared CLI output helpers
	tree.py       # Directory tree tool
	youtube.py    # YouTube downloader tool
	clock.py      # Full-screen seven-segment terminal clock
	cheque.py     # HK cheque wording (Chinese + English)
	compress.py   # PDF/video compression helpers
	plot.py       # CSV plotting with pyqtgraph (PyQt6)
	note.py       # Timestamped Markdown note manager
	coffee.py     # macOS awake hold for the whole coffee session
	coffee_activity.py # Local-agent activity heuristic
	coffee_awake.py    # Amphetamine / pmset hold and restore
tests/
	test_cheque.py
	test_note.py
	test_compress.py
	test_tree.py
	test_coffee.py
```

## License

See `LICENSE` for details.
