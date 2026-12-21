"""Entry point aplikasi PyMerge Studio, parsing argumen CLI (SCM & File Explorer), dan inisialisasi UI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
    

from PyQt6.QtWidgets import QApplication, QMessageBox

from src.integrations.database import DatabaseManager
from src.integrations.win_explorer import WindowsExplorerIntegrator
from src.ui.main_window import MainWindow


def build_arg_parser() -> argparse.ArgumentParser:
    """Membangun parser argumen baris perintah untuk integrasi Git, SCM, dan Windows 11 Explorer."""
    parser = argparse.ArgumentParser(
        prog="pymerge-studio",
        description="PyMerge Studio — Aplikasi Perbandingan & Penggabungan File/Folder Lintas-Format.",
    )
    parser.add_argument(
        "--diff",
        nargs=2,
        metavar=("LEFT", "RIGHT"),
        help="Buka perbandingan Two-Way antara LEFT dan RIGHT.",
    )
    parser.add_argument(
        "--merge",
        nargs=3,
        metavar=("LEFT", "BASE", "RIGHT"),
        help="Buka penggabungan Three-Way dengan Common Ancestor (BASE) di panel tengah.",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="MERGED_FILE",
        help="Path keluaran otomatis untuk hasil Three-Way Merge (digunakan oleh Git mergetool).",
    )
    parser.add_argument(
        "--folder",
        nargs=2,
        metavar=("SOURCE_DIR", "TARGET_DIR"),
        help="Buka perbandingan folder atau arsip .zip/.tar (Source modifiable, Target strictly read-only).",
    )
    parser.add_argument(
        "--queue",
        metavar="TARGET_PATH",
        help="Tambahkan file/folder ke antrean 'Queue for Comparison' dan keluar.",
    )
    parser.add_argument(
        "--open-or-pair",
        metavar="TARGET_PATH",
        help="Jika ada item di antrean perbandingan, pasangkan dengan TARGET_PATH; jika belum, masukkan ke antrean.",
    )
    parser.add_argument(
        "--register-explorer",
        action="store_true",
        help="Daftarkan menu konteks Windows 11 File Explorer di HKEY_CURRENT_USER (tanpa Admin).",
    )
    parser.add_argument(
        "--unregister-explorer",
        action="store_true",
        help="Hapus menu konteks Windows 11 File Explorer dari HKEY_CURRENT_USER.",
    )
    parser.add_argument(
        "positional_paths",
        nargs="*",
        help="Argumen posisional opsional: [LEFT RIGHT] atau [LEFT BASE RIGHT].",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Fungsi utama inisialisasi PyMerge Studio."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    # 1. Operasi registrasi menu konteks Windows 11 tanpa membuka jendela utama
    if args.register_explorer:
        integrator = WindowsExplorerIntegrator()
        integrator.register_context_menu(sys.executable, Path(__file__).resolve())
        print("Menu konteks Windows 11 Explorer berhasil didaftarkan ke HKEY_CURRENT_USER.")
        return 0

    if args.unregister_explorer:
        integrator = WindowsExplorerIntegrator()
        integrator.unregister_context_menu()
        print("Menu konteks Windows 11 Explorer berhasil dihapus.")
        return 0

    db = DatabaseManager()

    # 2. Penambahan item ke antrean dari klik kanan Windows 11 Explorer ("Queue for Comparison")
    if args.queue:
        db.enqueue_item(args.queue)
        print(f"Ditambahkan ke Comparison Queue: {Path(args.queue).resolve()}")
        return 0

    # 3. Penanganan "--open-or-pair" dari menu konteks Windows 11 ("Compare with PyMerge Studio")
    paired_from_queue: tuple[str, str] | None = None
    if args.open_or_pair:
        db.enqueue_item(args.open_or_pair)
        paired_from_queue = db.pop_pair_from_queue()
        if paired_from_queue is None:
            app_notify = QApplication(sys.argv)
            QMessageBox.information(
                None,
                "PyMerge Studio — Item Ditambahkan ke Antrean",
                f"Item pertama disimpan ke antrean perbandingan:\n{Path(args.open_or_pair).resolve()}\n\n"
                "Klik kanan berkas atau folder kedua di File Explorer lalu pilih "
                "'Compare with PyMerge Studio' untuk memulai perbandingan.",
            )
            return 0

    app = QApplication(sys.argv)
    app.setApplicationName("PyMerge Studio")
    app.setOrganizationName("PyMerge")

    window = MainWindow(db=db, merge_output_path=args.output)
    window.show()

    if paired_from_queue is not None:
        window.open_two_way_paths(paired_from_queue[0], paired_from_queue[1])
    elif args.diff:
        window.open_two_way_paths(args.diff[0], args.diff[1])
    elif args.merge:
        window.open_three_way_paths(args.merge[0], args.merge[1], args.merge[2], output_path=args.output)
    elif args.folder:
        window.open_folder_comparison(args.folder[0], args.folder[1])
    elif len(args.positional_paths) == 2:
        window.open_two_way_paths(args.positional_paths[0], args.positional_paths[1])
    elif len(args.positional_paths) == 3:
        window.open_three_way_paths(
            args.positional_paths[0],
            args.positional_paths[1],
            args.positional_paths[2],
            output_path=args.output,
        )

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())