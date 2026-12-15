# PyMerge (Phase 2) — Visual 2-Way File & Folder Comparison + Controlled One-Way Merge

PyMerge is a modular desktop application built with **Python 3.10+**, **PyQt6**, **`difflib`**, and **`sqlite3`**, inspired by **Araxis Merge** and modern **VS Code / Windows 11** tooling.

## What's New in Phase 2

- **2-Way Recursive Folder Comparison (`Folder Compare` Tab)**:
  - Compare entire directory trees side-by-side with recursive scanning and configurable ignore patterns (`.git`, `__pycache__`, `.venv`, `node_modules`, etc.).
  - Filter results by status (**Modified**, **Only in Target**, **Only in Source**, **Identical**) and live relative-path search.
  - Respects active comparison filters (**Ignore Whitespace**, **Ignore EOL**, **Ignore Case**, and **Regex Rules**) for text files and performs chunked binary comparisons for binary assets.
  - **Seamless Drill-Down**: Double-click any modified file in the folder tree to open it directly in the **File Compare** editor.
  - **Controlled One-Way Folder Sync (`Target → Source`)**: Copy selected files (`⇐ Copy to Source`) or sync all incoming changes (`⇇ Sync All`) into the Source folder with confirmation.
- **SQLite Schema Auto-Migration**:
  - Automatically migrates older `app_settings` tables (`value` → `value_json`) in `~/.pymerge/pymerge_state.db`.

## Core Features

- **Side-by-Side 2-Way File Diff & Merge Workspace**:
  - **Left Pane (Source — Editable)**: Full text editing, undo/redo, live re-diffing, and dirty-state tracking.
  - **Right Pane (Target — Read-Only)**: Protected incoming reference file with clear read-only visual indicators.
  - **Intra-Line Character Highlighting**: Highlights exact changed substrings within modified lines.
  - **Bezier Connector Bridge & Overview Minimap**: Visual ribbons linking corresponding diff hunks across panes plus an interactive full-document diff map.
- **Controlled One-Way File Merging (`Target → Source`)**:
  - Merge individual lines (`←`) or entire diff hunks (`⇐`) directly from Target into Source, or apply all incoming changes at once.
- **SQLite Session Snapshots & Rollback Checkpoints**:
  - Automatically captures session snapshots on load, before every merge operation, and before rollbacks, stored in `~/.pymerge/pymerge_state.db`.
  - Create manual checkpoints at any point and restore previous Source buffer states in one click.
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

Compare two specific files directly:
```bash
python main.py path/to/source.py path/to/target.py
```

Compare two folders directly:
```bash
python main.py path/to/source_dir path/to/target_dir
```

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+O` | Open Source file |
| `Ctrl+Shift+O` | Open Target file |
| `Ctrl+Shift+F` | Compare Folders... |
| `Ctrl+S` | Save Source file |
| `Ctrl+Shift+S` | Save Source file as... |
| `F5` | Reload & recompute diff (File or Folder) |
| `F8` / `Alt+Down` | Jump to next diff hunk |
| `F7` / `Alt+Up` | Jump to previous diff hunk |
| `Alt+Left` | Merge current hunk (`Target → Source`) |
| `Ctrl+Alt+Left` | Merge all hunks (`Target → Source`) |
| `Ctrl+K` | Toggle unchanged context folding |
| `Ctrl+H` | Toggle Snapshots & Rollback panel |
| `Ctrl+T` | Toggle Dark / Light theme |

## Project Structure

```text
pymerge/
├── main.py                    # Application entry point (supports file & folder CLI args)
├── requirements.txt           # All required dependencies (PyQt6)
├── README.md                  # Setup instructions, architecture overview, and usage guide
├── core/
│   ├── __init__.py
│   ├── diff_engine.py         # 2-way line & character-level diff logic (Source vs. Target)
│   ├── folder_diff.py         # 2-way recursive folder comparison & one-way sync engine
│   ├── filters.py             # Whitespace, line-ending (CRLF/LF), and Regex ignore rules
│   └── storage.py             # SQLite manager for merge session snapshots, history, and settings
└── ui/
    ├── __init__.py
    ├── styles.qss             # Modern Dark & Light theme QSS stylesheet (including tabs & tree)
    ├── main_window.py         # Ribbon toolbar, File/Folder workspace tabs, theme toggle, & shortcuts
    ├── diff_editor.py         # Side-by-side 2-way file editor with folding & manual merge session
    └── folder_diff_widget.py  # Side-by-side 2-way folder diff tree & one-way sync UI
```
