"""Tampilan hierarki folder & arsip virtual dengan split-view file comparison dan sync satu arah ketat."""

from __future__ import annotations

import datetime
import os
import shutil
import stat
import sys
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
from src.integrations.scm_integration import GitTargetSpec, ScmClient
from src.parsers.document_parser import DocumentKind, DocumentParser, ParsedDocument
from src.ui.diff_editor_view import DiffEditorView
from src.ui.media_compare_view import MediaCompareView


class _FolderWorkerSignals(QObject):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


class _FolderTask(QRunnable):
    """Tugas latar belakang QThreadPool untuk pemindaian folder besar, clone Git, & sinkronisasi."""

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
        self._scm_client = ScmClient()
        self._filter_config = FilterConfig()

        self.source_root: str | None = None
        self.target_root: str | None = None
        self._target_display_label: str | None = None
        self._temp_git_dir: Path | None = None
        self._pending_src_ro_tag: str = " [SOURCE - MODIFIABLE]"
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

        # --- TAMBAHAN: Tombol Expand / Collapse All ---
        self.btn_expand_all = QPushButton("Expand All", self)
        self.btn_expand_all.setToolTip("Buka semua folder di pohon direktori")
        self.btn_expand_all.clicked.connect(lambda: self.tree.expandAll())
        bar.addWidget(self.btn_expand_all)

        self.btn_collapse_all = QPushButton("Collapse All", self)
        self.btn_collapse_all.setToolTip("Tutup semua folder di pohon direktori")
        self.btn_collapse_all.clicked.connect(lambda: self.tree.collapseAll())
        bar.addWidget(self.btn_collapse_all)
        # ----------------------------------------------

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

    def cleanup_temp_git(self) -> None:
        """Menghapus direktori sementara hasil clone Git saat tab atau aplikasi ditutup."""
        target = self._temp_git_dir
        self._temp_git_dir = None
        if not target:
            return
        # Pengaman agar hanya menghapus subfolder hasil clone (g_* / pymerge_git_*), bukan folder induk temp/
        if target.name.startswith(("g_", "pymerge_git_")):
            self._scm_client.cleanup_temp_dir(target)

    @staticmethod
    def _is_url_or_git(path_str: str) -> bool:
        """Mendeteksi apakah path merupakan URL remote (HTTP/HTTPS/SSH/Git)."""
        lower = path_str.strip().lower()
        return lower.startswith(("http://", "https://", "ssh://", "git://", "git@")) or lower.endswith(".git")

    def load_folders(
        self,
        source_root: str,
        target_root: str,
        target_branch: str | None = None,
    ) -> None:
        """Memulai pemindaian pohon direktori, arsip virtual, atau URL Git secara asinkron."""
        self.cleanup_temp_git()
        self._target_display_label = None

        src_clean = source_root.strip()
        dst_clean = target_root.strip()
        is_src_url = ScmClient.is_git_url(src_clean)
        is_dst_url = ScmClient.is_git_url(dst_clean)

        if is_src_url:
            self.source_root = src_clean
            self.target_root = dst_clean
            self.btn_sync_now.setEnabled(False)
            self.chk_delete_extra_src.setEnabled(False)
            msg = "Source harus berupa folder lokal atau arsip (.zip/.tar), bukan URL Git remote."
            self.lbl_paths.setText(f"Source [TIDAK VALID]: {src_clean}")
            self.statusMessageChanged.emit(msg)
            QMessageBox.warning(self, "Source Tidak Valid", msg)
            return

        self.source_root = str(Path(src_clean).resolve())
        src_is_archive = FolderScanner.is_archive_path(self.source_root)
        src_ro_tag = " [ARCHIVE READ-ONLY]" if src_is_archive else " [SOURCE - MODIFIABLE]"
        self._pending_src_ro_tag = src_ro_tag

        # Disable tombol Sync & checkbox jika Source read-only atau Target adalah URL Git
        can_sync = (not src_is_archive) and (not is_dst_url)
        self.btn_sync_now.setEnabled(can_sync)
        self.chk_delete_extra_src.setEnabled(can_sync)

        if is_dst_url:
            reason = "Sinkronisasi dinonaktifkan karena Target berupa URL / repositori Git (Read-Only)."
            self.btn_sync_now.setToolTip(reason)
            self.chk_delete_extra_src.setToolTip(reason)
        elif src_is_archive:
            reason = "Sinkronisasi dinonaktifkan karena Source bersifat Read-Only."
            self.btn_sync_now.setToolTip(reason)
            self.chk_delete_extra_src.setToolTip(reason)
        else:
            self.btn_sync_now.setToolTip("Sinkronkan perubahan dari Target ke Source.")
            self.chk_delete_extra_src.setToolTip(
                "Jika dicentang, file yang hanya ada di Source (Removed) akan dihapus agar Source identik dengan Target."
            )

        if is_dst_url:
            self.target_root = dst_clean
            branch_note = f" (branch: {target_branch})" if target_branch else ""
            self.lbl_paths.setText(
                f"Source{src_ro_tag}: {self.source_root}   |   Target [CLONING GIT...]: {dst_clean}{branch_note}"
            )
            self.statusMessageChanged.emit(
                f"Meng-clone repositori Git{branch_note} ke folder sementara read-only..."
            )
            task = _FolderTask(
                lambda _: self._scm_client.clone_remote_to_temp(dst_clean, branch=target_branch)
            )
            task.signals.finished.connect(self._on_git_clone_finished)
            task.signals.failed.connect(self._on_git_clone_failed)
            self._thread_pool.start(task)
            return

        self.target_root = str(Path(dst_clean).resolve())
        self.lbl_paths.setText(
            f"Source{src_ro_tag}: {self.source_root}   |   Target [STRICT READ-ONLY]: {self.target_root}"
        )
        self.rescan()

    def _on_git_clone_finished(self, res: object) -> None:
        if not isinstance(res, tuple) or len(res) != 2:
            self._on_git_clone_failed("Hasil clone Git tidak valid.")
            return

        resolved_target, spec = res
        if not isinstance(resolved_target, Path) or not isinstance(spec, GitTargetSpec):
            self._on_git_clone_failed("Format hasil clone Git tidak sesuai.")
            return

        # Simpan root temp_dir (jika subpath ada, naik ke folder pymerge_git_*)
        temp_root = resolved_target
        if spec.subpath:
            parts_count = len(Path(spec.subpath).parts)
            for _ in range(parts_count):
                temp_root = temp_root.parent
        self._temp_git_dir = temp_root

        if not resolved_target.exists() or not resolved_target.is_dir():
            self.cleanup_temp_git()
            self._on_git_clone_failed(
                f"Subpath hasil clone bukan direktori yang valid: {resolved_target}"
            )
            return

        self.target_root = str(resolved_target.resolve())
        branch_tag = f" @{spec.branch}" if spec.branch else ""
        sub_tag = f" /{spec.subpath}" if spec.subpath else ""
        self._target_display_label = f"{spec.repo_url}{branch_tag}{sub_tag}"

        self.lbl_paths.setText(
            f"Source{self._pending_src_ro_tag}: {self.source_root}   |   "
            f"Target [GIT READ-ONLY]: {self._target_display_label}"
        )
        self.statusMessageChanged.emit(
            f"Clone selesai ({self._target_display_label}). Memulai pemindaian..."
        )
        self.rescan()

    def _on_git_clone_failed(self, err: str) -> None:
        self.lbl_paths.setText(f"Source: {self.source_root}   |   Target [GIT CLONE GAGAL]")
        self.statusMessageChanged.emit(f"Gagal clone repositori Git: {err}")
        QMessageBox.critical(self, "Gagal Clone Git Remote", f"Tidak dapat mengambil repositori:\n\n{err}")

    def rescan(self) -> None:
        if not self.source_root or not self.target_root:
            return
        if ScmClient.is_git_url(self.source_root) or ScmClient.is_git_url(self.target_root):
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
                dir_item = QTreeWidgetItem([f"📁 {node.name}", "Folder", "", "", "", ""])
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
        target_label = self._target_display_label or self.target_root
        msg = (
            f"Sinkronisasi Satu Arah (Target → Source):\n\n"
            f"• Source (Akan Dimodifikasi): {self.source_root}\n"
            f"• Target (STRICTLY READ-ONLY): {target_label}\n"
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