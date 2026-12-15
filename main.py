"""Application entry point for PyMerge (Phase 2: File & Folder Compare)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from core.storage import StorageManager
from ui.main_window import MainWindow


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pymerge",
        description="Visual 2-way file & folder comparison and controlled one-way merge application.",
    )
    parser.add_argument(
        "source",
        nargs="?",
        type=Path,
        help="Optional path to editable Source file or directory (left pane).",
    )
    parser.add_argument(
        "target",
        nargs="?",
        type=Path,
        help="Optional path to read-only Target reference file or directory (right pane).",
    )
    parser.add_argument(
        "--theme",
        choices=["dark", "light"],
        default=None,
        help="Override UI color theme on launch (default: persisted setting or dark).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional custom SQLite database path for session snapshots and history.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])

    app = QApplication(sys.argv)
    app.setApplicationName("PyMerge")
    app.setOrganizationName("PyMerge")

    storage = StorageManager(db_path=args.db)
    qss_path = Path(__file__).resolve().parent / "ui" / "styles.qss"

    window = MainWindow(
        storage=storage,
        qss_path=qss_path,
        initial_source=args.source,
        initial_target=args.target,
        initial_theme=args.theme,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
