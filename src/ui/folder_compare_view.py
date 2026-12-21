"""Tampilan hierarki folder & arsip virtual dengan split-view file comparison dan sync satu arah ketat."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.filters import FilterConfig
from src.core.folder_sync import (
    FileCompareStatus,
    FolderEntryNode,
    FolderScanner,
    OneWayFolderSynchronizer,
)
from src.parsers.document_parser import DocumentKind, DocumentParser, ParsedDocument
from src.ui.diff_editor_view import DiffEditorView
from src.ui.media_compare_view import MediaCompareView


class _FolderWorkerSignals(QObject):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


class _FolderTask(QRunnable):
    """Tugas latar belakang QThreadPool untuk pemindaian folder besar & sinkronisasi satu arah."""

    def __init__(self, fn: Callable[[_FolderWorkerSignals], object]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = _FolderWorkerSignals()

    def run(self) -> None:
        try:
            res = self._fn(self.signals)
            self.signals.finished.emit(res)
        except Exception as exc:  # noqa: BLE001
            self.signals.failed.emit(str(exc))


class FolderCompareView(QWidget):
    """Tampilan pohon perbandingan folder dengan mode split-view & sinkronisasi Source-only ketat."""

    statusMessageChanged = pyqtSignal(str)
    openFileTabRequested = pyqtSignal(str, str)  # (left_ref, right_ref)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_dark = True
        self._thread_pool = QThreadPool.globalInstance()
        self._scanner = FolderScanner()
        self._doc_parser = DocumentParser()
        self._filter_config = FilterConfig()

        self.source_root: str | None = None
        self.target_root: str | None = None
        self._root_node: FolderEntryNode | None = None
        self._node_by_item_id: dict[int, FolderEntryNode] = {}
        self._split_enabled: bool = True

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Baris informasi jalur Source (Editable) vs Target (Strictly Read-Only)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        bar.setSpacing(10)

        self.lbl_paths = QLabel("Source: -  |  Target [READ-ONLY]: -")
        self.lbl_paths.setObjectName("PaneHeaderLabel")
        bar.addWidget(self.lbl_paths, 1)

        bar.addWidget(QLabel("Filter Tampilan:"))
        self.cmb_status_filter = QComboBox(self)
        self.cmb_status_filter.addItems(
            [
                "Semua Item (All)",
                "Hanya Perbedaan (Differences Only)",
                "Changed (Dimodifikasi)",
                "Inserted (Hanya di Target)",
                "Removed (Hanya di Source)",
            ]
        )
        self.cmb_status_filter.currentIndexChanged.connect(self._rebuild_tree_display)
        bar.addWidget(self.cmb_status_filter)

        self.chk_delete_extra_src = QCheckBox("Hapus file ekstra di Source saat Sync", self)
        self.chk_delete_extra_src.setToolTip(
            "Jika dicentang, file yang hanya ada di Source (Removed) akan dihapus agar Source identik dengan Target. "
            "Panel Target tetap 100% READ-ONLY."
        )
        bar.addWidget(self.chk_delete_extra_src)

        self.btn_sync_now = QPushButton("Sync Target → Source", self)
        self.btn_sync_now.setObjectName("PrimaryActionButton")
        self.btn_sync_now.clicked.connect(self.execute_one_way_sync)
        bar.addWidget(self.btn_sync_now)

        root.addLayout(bar)

        # Splitter vertikal: Atas = Pohon Direktori; Bawah = Split-View File Comparison
        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        root.addWidget(self.splitter, 1)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(
            [
                "Relative Path / Name",
                "Status",
                "Source Size",
                "Target Size",
                "Source Modified",
                "Target Modified",
            ]
        )
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.tree.currentItemChanged.connect(self._on_tree_selection_changed)
        self.tree.itemDoubleClicked.connect(self._on_tree_double_clicked)
        self.splitter.addWidget(self.tree)

        # Panel bawah: Embedded Two-Way File Comparison (Target strictly read-only)
        self.bottom_container = QWidget(self)
        bottom_layout = QVBoxLayout(self.bottom_container)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(0)

        self.embedded_stack = QStackedWidget(self)
        self.embedded_placeholder = QLabel(
            "Pilih berkas pada daftar folder di atas untuk melihat perbandingan isi secara langsung (Two-Way Split View)."
        )
        self.embedded_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.embedded_stack.addWidget(self.embedded_placeholder)

        self.embedded_diff_editor = DiffEditorView(mode="two_way", read_only_right=True, parent=self)
        self.embedded_diff_editor.statusMessageChanged.connect(self.statusMessageChanged.emit)
        self.embedded_stack.addWidget(self.embedded_diff_editor)

        self.embedded_media_view = MediaCompareView(self)
        self.embedded_media_view.statusMessageChanged.connect(self.statusMessageChanged.emit)
        self.embedded_stack.addWidget(self.embedded_media_view)

        bottom_layout.addWidget(self.embedded_stack, 1)
        self.splitter.addWidget(self.bottom_container)
        self.splitter.setSizes([340, 360])

    def set_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        self.embedded_diff_editor.set_theme(is_dark)
        self.embedded_media_view.set_theme(is_dark)
        self._rebuild_tree_display()

    def set_filter_config(self, config: FilterConfig) -> None:
        self._filter_config = config
        self.embedded_diff_editor.set_filter_config(config)
        self.rescan()

    def set_split_view_enabled(self, enabled: bool) -> None:
        """Mengaktifkan atau menyembunyikan panel bawah mode Two-way with file comparison."""
        self._split_enabled = enabled
        self.bottom_container.setVisible(enabled)

    def load_folders(self, source_root: str, target_root: str) -> None:
        """Memulai pemindaian pohon direktori atau arsip virtual .zip/.tar secara asinkron."""
        self.source_root = str(Path(source_root).resolve())
        self.target_root = str(Path(target_root).resolve())

        src_ro_tag = " [ARCHIVE READ-ONLY]" if FolderScanner.is_archive_path(self.source_root) else " [SOURCE - MODIFIABLE]"
        self.lbl_paths.setText(
            f"Source{src_ro_tag}: {self.source_root}   |   Target [STRICT READ-ONLY]: {self.target_root}"
        )
        self.btn_sync_now.setEnabled(not FolderScanner.is_archive_path(self.source_root))
        self.rescan()

    def rescan(self) -> None:
        if not self.source_root or not self.target_root:
            return
        src = self.source_root
        dst = self.target_root
        cfg = self._filter_config

        self.statusMessageChanged.emit("Memindai struktur direktori secara rekursif...")
        task = _FolderTask(
            lambda sig: self._scanner.scan(
                src,
                dst,
                filter_config=cfg,
                progress_callback=lambda pct, rel: sig.progress.emit(pct, rel),
            )
        )
        task.signals.progress.connect(
            lambda pct, rel: self.statusMessageChanged.emit(f"Memindai folder ({pct}%): {rel}")
        )
        task.signals.finished.connect(self._on_scan_finished)
        task.signals.failed.connect(lambda err: self.statusMessageChanged.emit(f"Gagal memindai folder: {err}"))
        self._thread_pool.start(task)

    def _on_scan_finished(self, root_obj: object) -> None:
        if not isinstance(root_obj, FolderEntryNode):
            return
        self._root_node = root_obj
        self._rebuild_tree_display()

        counts = {
            FileCompareStatus.CHANGED: 0,
            FileCompareStatus.INSERTED: 0,
            FileCompareStatus.REMOVED: 0,
            FileCompareStatus.UNCHANGED: 0,
        }

        def _count(node: FolderEntryNode) -> None:
            if not node.is_dir and node.status in counts:
                counts[node.status] += 1
            for ch in node.children:
                _count(ch)

        _count(root_obj)
        self.statusMessageChanged.emit(
            f"Folder Scan Selesai — Changed: {counts[FileCompareStatus.CHANGED]} | "
            f"Inserted (Target only): {counts[FileCompareStatus.INSERTED]} | "
            f"Removed (Source only): {counts[FileCompareStatus.REMOVED]} | "
            f"Unchanged: {counts[FileCompareStatus.UNCHANGED]}"
        )

    @staticmethod
    def _format_size(size: int | None) -> str:
        if size is None:
            return "—"
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{size / 1024.0:.1f} KB"
        return f"{size / (1024.0 * 1024.0):.2f} MB"

    @staticmethod
    def _format_mtime(ts: float | None) -> str:
        if not ts:
            return "—"
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

    def _status_style(self, status: FileCompareStatus) -> tuple[str, QColor, QColor]:
        if status == FileCompareStatus.REMOVED:
            bg = QColor(244, 63, 94, 42) if self._is_dark else QColor(254, 205, 211, 175)
            fg = QColor("#fda4af") if self._is_dark else QColor("#be123c")
            return "Removed (Source Only)", bg, fg
        if status == FileCompareStatus.INSERTED:
            bg = QColor(16, 185, 129, 42) if self._is_dark else QColor(167, 243, 208, 175)
            fg = QColor("#6ee7b7") if self._is_dark else QColor("#047857")
            return "Inserted (Target Only)", bg, fg
        if status == FileCompareStatus.CHANGED:
            bg = QColor(99, 102, 241, 46) if self._is_dark else QColor(199, 210, 254, 180)
            fg = QColor("#a5b4fc") if self._is_dark else QColor("#3730a3")
            return "Changed (Modified)", bg, fg
        if status == FileCompareStatus.FOLDER:
            bg = QColor(0, 0, 0, 0)
            fg = QColor("#93c5fd") if self._is_dark else QColor("#1d4ed8")
            return "Folder", bg, fg
        bg = QColor(0, 0, 0, 0)
        fg = QColor("#94a3b8") if self._is_dark else QColor("#64748b")
        return "Unchanged", bg, fg

    def _passes_filter(self, status: FileCompareStatus) -> bool:
        mode = self.cmb_status_filter.currentIndex()
        if mode == 0:
            return True
        if mode == 1:
            return status != FileCompareStatus.UNCHANGED
        if mode == 2:
            return status == FileCompareStatus.CHANGED
        if mode == 3:
            return status == FileCompareStatus.INSERTED
        if mode == 4:
            return status == FileCompareStatus.REMOVED
        return True

    def _rebuild_tree_display(self) -> None:
        self.tree.clear()
        self._node_by_item_id.clear()
        if self._root_node is None:
            return

        bold_font = QFont()
        bold_font.setBold(True)

        def _populate(parent_widget: QTreeWidget | QTreeWidgetItem, node: FolderEntryNode) -> bool:
            if node.is_dir:
                dir_item = QTreeWidgetItem(
                    [
                        f"📁 {node.name}",
                        "Folder",
                        "",
                        "",
                        "",
                        "",
                    ]
                )
                dir_item.setFont(0, bold_font)
                any_visible_child = False
                for child in node.children:
                    if _populate(dir_item, child):
                        any_visible_child = True

                if node.relative_path == "" or any_visible_child or self.cmb_status_filter.currentIndex() == 0:
                    if isinstance(parent_widget, QTreeWidget):
                        parent_widget.addTopLevelItem(dir_item)
                    else:
                        parent_widget.addChild(dir_item)
                    self._node_by_item_id[id(dir_item)] = node
                    dir_item.setExpanded(True)
                    return True
                return False

            if not self._passes_filter(node.status):
                return False

            label, bg, fg = self._status_style(node.status)
            item = QTreeWidgetItem(
                [
                    f"📄 {node.name}",
                    label,
                    self._format_size(node.source_size),
                    self._format_size(node.target_size),
                    self._format_mtime(node.source_mtime),
                    self._format_mtime(node.target_mtime),
                ]
            )
            for col in range(6):
                if bg.alpha() > 0:
                    item.setBackground(col, QBrush(bg))
                item.setForeground(col, QBrush(fg))

            if isinstance(parent_widget, QTreeWidget):
                parent_widget.addTopLevelItem(item)
            else:
                parent_widget.addChild(item)
            self._node_by_item_id[id(item)] = node
            return True

        for top_child in self._root_node.children:
            _populate(self.tree, top_child)

    def _on_tree_selection_changed(self, current: QTreeWidgetItem | None, _: QTreeWidgetItem | None) -> None:
        if not self._split_enabled or current is None:
            return
        node = self._node_by_item_id.get(id(current))
        if node is None or node.is_dir:
            self.embedded_stack.setCurrentWidget(self.embedded_placeholder)
            return

        self._load_node_into_split_preview(node)

    def _on_tree_double_clicked(self, item: QTreeWidgetItem, _: int) -> None:
        node = self._node_by_item_id.get(id(item))
        if node is None or node.is_dir:
            return
        if node.source_full_path and node.target_full_path:
            self.openFileTabRequested.emit(node.source_full_path, node.target_full_path)

    def _load_node_into_split_preview(self, node: FolderEntryNode) -> None:
        src_ref = node.source_full_path
        dst_ref = node.target_full_path
        sample_ref = dst_ref or src_ref
        if not sample_ref:
            return

        kind = DocumentParser.detect_kind(sample_ref)
        if kind == DocumentKind.IMAGE and src_ref and dst_ref:
            self.embedded_stack.setCurrentWidget(self.embedded_media_view)
            self.embedded_media_view.load_images(
                src_ref,
                dst_ref,
                left_label=f"Source: {node.relative_path}",
                right_label=f"Target [READ-ONLY]: {node.relative_path}",
            )
            return

        if kind == DocumentKind.BINARY and src_ref and dst_ref:
            self.embedded_stack.setCurrentWidget(self.embedded_media_view)
            self.embedded_media_view.load_binaries(src_ref, dst_ref)
            return

        # Ekstrak teks/dokumen secara asinkron di QThreadPool agar UI tetap responsif
        def _extract_pair(_: _FolderWorkerSignals) -> tuple[ParsedDocument | None, ParsedDocument | None]:
            p_src = self._doc_parser.parse(src_ref) if src_ref else None
            p_dst = self._doc_parser.parse(dst_ref) if dst_ref else None
            return p_src, p_dst

        task = _FolderTask(_extract_pair)
        task.signals.finished.connect(
            lambda pair: self._apply_extracted_preview(node, pair)  # type: ignore[arg-type]
        )
        task.signals.failed.connect(
            lambda err: self.statusMessageChanged.emit(f"Gagal memuat pratinjau file: {err}")
        )
        self._thread_pool.start(task)

    def _apply_extracted_preview(
        self,
        node: FolderEntryNode,
        pair: tuple[ParsedDocument | None, ParsedDocument | None],
    ) -> None:
        p_src, p_dst = pair
        left_text = p_src.text if p_src is not None else ""
        right_text = p_dst.text if p_dst is not None else ""

        self.embedded_stack.setCurrentWidget(self.embedded_diff_editor)
        self.embedded_diff_editor.load_two_way(
            left_text=left_text,
            right_text=right_text,
            left_label=f"Source: {node.relative_path}",
            right_label=f"Target: {node.relative_path}",
            left_path=node.source_full_path,
            right_path=node.target_full_path,
            read_only_right=True,
        )

    def execute_one_way_sync(self) -> None:
        """Menjalankan sinkronisasi satu arah ketat: HANYA panel Source yang dimodifikasi; Target READ-ONLY."""
        if not self.source_root or not self.target_root or self._root_node is None:
            return

        delete_extra = self.chk_delete_extra_src.isChecked()
        msg = (
            f"Sinkronisasi Satu Arah (Target → Source):\n\n"
            f"• Source (Akan Dimodifikasi): {self.source_root}\n"
            f"• Target (STRICTLY READ-ONLY): {self.target_root}\n"
            f"• Hapus file ekstra di Source: {'YA' if delete_extra else 'TIDAK'}\n\n"
            f"Panel Target tidak akan pernah diubah. Lanjutkan sinkronisasi ke Source?"
        )
        reply = QMessageBox.question(
            self,
            "Konfirmasi Sinkronisasi Satu Arah ke Source",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        src = self.source_root
        dst = self.target_root
        root_node = self._root_node

        def _do_sync(_: _FolderWorkerSignals) -> list[str]:
            syncer = OneWayFolderSynchronizer(src, dst)
            return syncer.synchronize_tree(root_node, delete_extra_in_source=delete_extra)

        self.statusMessageChanged.emit("Menjalankan sinkronisasi satu arah ke panel Source...")
        task = _FolderTask(_do_sync)
        task.signals.finished.connect(self._on_sync_completed)
        task.signals.failed.connect(
            lambda err: QMessageBox.critical(self, "Error Sinkronisasi Folder", err)
        )
        self._thread_pool.start(task)

    def _on_sync_completed(self, logs_obj: object) -> None:
        logs = logs_obj if isinstance(logs_obj, list) else []
        QMessageBox.information(
            self,
            "Sinkronisasi Selesai",
            f"Berhasil menyinkronkan {len(logs)} operasi ke panel Source.\n"
            f"Panel Target tetap tidak tersentuh (Read-Only).",
        )
        self.rescan()

    def navigate_next_change(self) -> bool:
        if self.embedded_stack.currentWidget() is self.embedded_diff_editor:
            return self.embedded_diff_editor.navigate_next_change()
        if self.embedded_stack.currentWidget() is self.embedded_media_view:
            return self.embedded_media_view.navigate_next_diff()
        return False

    def navigate_prev_change(self) -> bool:
        if self.embedded_stack.currentWidget() is self.embedded_diff_editor:
            return self.embedded_diff_editor.navigate_prev_change()
        if self.embedded_stack.currentWidget() is self.embedded_media_view:
            return self.embedded_media_view.navigate_prev_diff()
        return False