# PyMerge — Visual 2-Way File Comparison & Controlled One-Way Merge Tool

PyMerge is a modular desktop application built with **Python 3.10+**, **PyQt6**, **`difflib`**, and **`sqlite3`**, inspired by **Araxis Merge** and modern **VS Code / Windows 11** tooling.

## Features

- **Side-by-Side 2-Way Diff & Merge Workspace**:
  - **Left Pane (Source — Editable)**: Full text editing, undo/redo, live re-diffing, and dirty-state tracking.
  - **Right Pane (Target — Read-Only)**: Protected incoming reference file with clear read-only visual indicators.
  - **Intra-Line Character Highlighting**: Highlights exact changed substrings within modified lines.
  - **Bezier Connector Bridge & Overview Minimap**: Visual ribbons linking corresponding diff hunks across panes plus an interactive full-document diff map.
- **Controlled One-Way Merging (`Target → Source`)**:
  - Merge individual lines (`←`) or entire diff hunks (`⇐`) directly from Target into Source, or apply all incoming changes at once.
- **SQLite Session Snapshots & Rollback Checkpoints**:
  - Automatically captures session snapshots on load, before every merge operation, and before rollbacks, stored in `~/.pymerge/pymerge_state.db`.
  - Create manual checkpoints at any point and restore previous Source buffer states in one click.
  - Persists recent comparison file pairs and user theme/filter preferences.
- **Configurable Comparison Filters**:
  - Ignore whitespace changes, normalize line endings (`CRLF` vs. `LF`), ignore case, and apply custom regular expression ignore rules (e.g., timestamps, build hashes, comments).
- **Collapsible Unchanged Context Folding**:
  - Fold long runs of identical lines with configurable context padding (`3` lines default) to focus on active changes.
- **Modern Dark & Light Themes**:
  - Instant switching between VS Code / Windows 11 Dark Mode (default) and Light Mode via `ui/styles.qss`.

## Setup & Installation

```bash
cd pymerge
python -m venv .venv

# Activate virtual environment:
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

## Running the Application

Launch with the built-in interactive sample workspace:

```bash
python main.py
```

Or open two specific files directly from the command line:

```bash
python main.py path/to/source.py path/to/target.py
```

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+O` | Open Source file |
| `Ctrl+Shift+O` | Open Target file |
| `Ctrl+S` | Save Source file |
| `Ctrl+Shift+S` | Save Source file as... |
| `F5` | Reload & recompute diff |
| `F8` / `Alt+Down` | Jump to next diff hunk |
| `F7` / `Alt+Up` | Jump to previous diff hunk |
| `Alt+Left` | Merge current hunk (`Target → Source`) |
| `Ctrl+Alt+Left` | Merge all hunks (`Target → Source`) |
| `Ctrl+K` | Toggle unchanged context folding |
| `Ctrl+H` | Toggle Snapshots & Rollback panel |
| `Ctrl+T` | Toggle Dark / Light theme |

## Architecture Overview

- **`core/filters.py`**: Stateless line-normalization engine supporting EOL normalization, horizontal whitespace collapsing, case folding, and compiled regex stripping.
- **`core/diff_engine.py`**: Pure Python 2-way diffing engine using `difflib.SequenceMatcher` to align Source and Target rows, compute character-level `InlineSpans`, identify `DiffHunks` and `FoldRegions`, and execute deterministic line/hunk merges.
- **`core/storage.py`**: Thread-safe `sqlite3` persistence layer (WAL mode) managing `comparison_history`, `session_snapshots`, and `app_settings`.
- **`ui/diff_editor.py`**: Custom PyQt6 side-by-side diff editor combining synchronized `QPlainTextEdit` panes, custom line-number/fold/merge gutters, a central cubic-Bezier hunk connector bridge, and an overview minimap.
- **`ui/main_window.py`**: Top action ribbon, file path bars, filter toolbar, regex rule editor dialog, and dockable SQLite snapshot/rollback timeline.
- **`ui/styles.qss`**: Dedicated QSS stylesheet supporting dynamic `[theme="dark"]` and `[theme="light"]` properties.
