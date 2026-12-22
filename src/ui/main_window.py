"""Jendela utama PyMerge Studio dengan tema Dark & Light QSS, tab sesi, dan pemrosesan latar belakang."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.diff_engine import ThreeWayDiffResult, TwoWayDiffResult
from src.core.filters import FilterConfig, RegexFilterRule
from src.core.folder_sync import FolderScanner
from src.integrations.database import DatabaseManager
from src.integrations.scm_integration import ScmClient, ScmType
from src.integrations.win_explorer import WindowsExplorerIntegrator
from src.parsers.document_parser import DocumentKind, DocumentParser, ParsedDocument
from src.reports.report_exporter import ReportExporter
from src.ui.diff_editor_view import DiffEditorView
from src.ui.folder_compare_view import FolderCompareView
from src.ui.media_compare_view import MediaCompareView
from src.ui.ribbon_bar import RibbonBar


DARK_QSS = """
QMainWindow, QWidget {
    background-color: #12161f;
    color: #e2e8f0;
    font-family: "Segoe UI", sans-serif;
    font-size: 10pt;
}
#RibbonContainer {
    background-color: #181e2a;
    border-bottom: 1px solid #2a3446;
}
#RibbonTabs::pane {
    border: none;
    background-color: #181e2a;
}
#RibbonTabs QTabBar::tab {
    background-color: #141923;
    color: #94a3b8;
    padding: 5px 14px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    margin-right: 2px;
}
#RibbonTabs QTabBar::tab:selected {
    background-color: #1e2636;
    color: #60a5fa;
    font-weight: bold;
}
#RibbonGroup {
    background-color: #1e2636;
    border: 1px solid #2e3a4f;
    border-radius: 6px;
}
#RibbonGroupCaption {
    color: #7c8ba1;
    font-size: 8pt;
}
#RibbonButton {
    background-color: #252f42;
    color: #e2e8f0;
    border: 1px solid #35435c;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 8.5pt;
}
#RibbonButton:hover {
    background-color: #313e57;
    border-color: #60a5fa;
}
#RibbonButton:checked {
    background-color: #1d4ed8;
    border-color: #93c5fd;
    color: #ffffff;
}
#RibbonPrimaryButton, #PrimaryActionButton {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #3b82f6;
    border-radius: 5px;
    padding: 4px 10px;
    font-weight: bold;
    font-size: 8.5pt;
}
#RibbonPrimaryButton:hover, #PrimaryActionButton:hover {
    background-color: #1d4ed8;
}
#PaneHeaderLabel {
    background-color: #1a2130;
    color: #cbd5e1;
    padding: 5px 10px;
    border: 1px solid #2b3548;
    border-radius: 4px;
    font-weight: 600;
}
#PaneHeaderCenterLabel {
    background-color: #1b2a38;
    color: #6ee7b7;
    padding: 5px 10px;
    border: 1px solid #254e58;
    border-radius: 4px;
    font-weight: 600;
}
#StatsBadgeLabel {
    background-color: #1e2636;
    color: #93c5fd;
    padding: 4px 10px;
    border: 1px solid #2e3a4f;
    border-radius: 4px;
    font-weight: 600;
}
QPlainTextEdit, QTableWidget, QTreeWidget, QListWidget {
    background-color: #0f131a;
    color: #e2e8f0;
    border: 1px solid #263042;
    selection-background-color: #2563eb;
}
QHeaderView::section {
    background-color: #1a2130;
    color: #cbd5e1;
    padding: 5px;
    border: 1px solid #263042;
}
QTabWidget::pane {
    border-top: 1px solid #2a3446;
}
QTabBar::tab {
    background-color: #161c27;
    color: #94a3b8;
    padding: 7px 14px;
    border: 1px solid #252f42;
    border-bottom: none;
}
QTabBar::tab:selected {
    background-color: #1e2636;
    color: #ffffff;
    font-weight: bold;
}
QPushButton {
    background-color: #252f42;
    color: #e2e8f0;
    border: 1px solid #35435c;
    border-radius: 5px;
    padding: 5px 12px;
}
QPushButton:hover {
    background-color: #313e57;
}
QLineEdit, QComboBox {
    background-color: #161c27;
    color: #e2e8f0;
    border: 1px solid #35435c;
    border-radius: 4px;
    padding: 4px 8px;
}
QStatusBar {
    background-color: #161c27;
    color: #94a3b8;
    border-top: 1px solid #2a3446;
}
"""

LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #f8fafc;
    color: #0f172a;
    font-family: "Segoe UI", sans-serif;
    font-size: 10pt;
}
#RibbonContainer {
    background-color: #eef2f6;
    border-bottom: 1px solid #cbd5e1;
}
#RibbonTabs::pane {
    border: none;
    background-color: #eef2f6;
}
#RibbonTabs QTabBar::tab {
    background-color: #e2e8f0;
    color: #475569;
    padding: 5px 14px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    margin-right: 2px;
}
#RibbonTabs QTabBar::tab:selected {
    background-color: #ffffff;
    color: #1d4ed8;
    font-weight: bold;
}
#RibbonGroup {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
}
#RibbonGroupCaption {
    color: #64748b;
    font-size: 8pt;
}
#RibbonButton {
    background-color: #f1f5f9;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 8.5pt;
}
#RibbonButton:hover {
    background-color: #e2e8f0;
    border-color: #2563eb;
}
#RibbonButton:checked {
    background-color: #2563eb;
    border-color: #1d4ed8;
    color: #ffffff;
}
#RibbonPrimaryButton, #PrimaryActionButton {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #1d4ed8;
    border-radius: 5px;
    padding: 4px 10px;
    font-weight: bold;
    font-size: 8.5pt;
}
#RibbonPrimaryButton:hover, #PrimaryActionButton:hover {
    background-color: #1d4ed8;
}
#PaneHeaderLabel {
    background-color: #e2e8f0;
    color: #1e293b;
    padding: 5px 10px;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    font-weight: 600;
}
#PaneHeaderCenterLabel {
    background-color: #d1fae5;
    color: #065f46;
    padding: 5px 10px;
    border: 1px solid #6ee7b7;
    border-radius: 4px;
    font-weight: 600;
}
#StatsBadgeLabel {
    background-color: #e0e7ff;
    color: #1e40af;
    padding: 4px 10px;
    border: 1px solid #c7d2fe;
    border-radius: 4px;
    font-weight: 600;
}
QPlainTextEdit, QTableWidget, QTreeWidget, QListWidget {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    selection-background-color: #2563eb;
}
QHeaderView::section {
    background-color: #f1f5f9;
    color: #1e293b;
    padding: 5px;
    border: 1px solid #cbd5e1;
}
QTabBar::tab {
    background-color: #e2e8f0;
    color: #475569;
    padding: 7px 14px;
    border: 1px solid #cbd5e1;
    border-bottom: none;
}
QTabBar::tab:selected {
    background-color: #ffffff;
    color: #0f172a;
    font-weight: bold;
}
QPushButton {
    background-color: #f1f5f9;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 5px 12px;
}
QLineEdit, QComboBox {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 4px 8px;
}
QStatusBar {
    background-color: #eef2f6;
    color: #475569;
    border-top: 1px solid #cbd5e1;
}
"""


class _MainWorkerSignals(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


class _MainAsyncTask(QRunnable):
    """Tugas latar belakang QThreadPool untuk ekstraksi dokumen/PDF besar dan operasi SCM."""

    def __init__(self, fn: Callable[[], object]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = _MainWorkerSignals()

    def run(self) -> None:
        try:
            result = self._fn()
            self.signals.finished.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.signals.failed.emit(str(exc))


class RegexPresetsDialog(QDialog):
    """Dialog manajemen aturan filter pola Regular Expressions yang tersimpan di SQLite."""

    def __init__(self, db: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Regex Filter Presets — PyMerge Studio")
        self.resize(680, 420)
        self._db = db

        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Aktif", "Nama Preset", "Pola Regex", "Pengganti"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        form = QHBoxLayout()
        self.edt_name = QLineEdit(self)
        self.edt_name.setPlaceholderText("Nama aturan (mis. Build Header)")
        self.edt_pattern = QLineEdit(self)
        self.edt_pattern.setPlaceholderText(r"Pola Regex (mis. ^# Generated on .*$)")
        self.edt_repl = QLineEdit(self)
        self.edt_repl.setPlaceholderText("Replacement (opsional)")
        btn_add = QPushButton("Tambah / Simpan", self)
        btn_add.clicked.connect(self._add_preset)
        btn_del = QPushButton("Hapus Terpilih", self)
        btn_del.clicked.connect(self._delete_selected)

        form.addWidget(self.edt_name)
        form.addWidget(self.edt_pattern, 1)
        form.addWidget(self.edt_repl)
        form.addWidget(btn_add)
        form.addWidget(btn_del)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self._reload_table()

    def _reload_table(self) -> None:
        presets = self._db.get_regex_presets(only_enabled=False)
        self.table.setRowCount(len(presets))
        for row_idx, rec in enumerate(presets):
            chk = QCheckBox(self)
            chk.setChecked(rec.is_enabled)
            chk.stateChanged.connect(
                lambda state, pid=rec.id: self._db.toggle_regex_preset(pid, state == Qt.CheckState.Checked.value)
            )
            self.table.setCellWidget(row_idx, 0, chk)

            name_item = QTableWidgetItem(rec.name)
            name_item.setData(Qt.ItemDataRole.UserRole, rec.id)
            self.table.setItem(row_idx, 1, name_item)
            self.table.setItem(row_idx, 2, QTableWidgetItem(rec.pattern))
            self.table.setItem(row_idx, 3, QTableWidgetItem(rec.replacement))

    def _add_preset(self) -> None:
        name = self.edt_name.text().strip()
        pattern = self.edt_pattern.text().strip()
        if not name or not pattern:
            QMessageBox.warning(self, "Input Tidak Lengkap", "Nama dan pola Regex wajib diisi.")
            return
        self._db.save_regex_preset(name=name, pattern=pattern, replacement=self.edt_repl.text(), is_enabled=True)
        self.edt_name.clear()
        self.edt_pattern.clear()
        self.edt_repl.clear()
        self._reload_table()

    def _delete_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 1)
        if item is None:
            return
        pid = int(item.data(Qt.ItemDataRole.UserRole))
        self._db.delete_regex_preset(pid)
        self._reload_table()


class QueueManagerDialog(QDialog):
    """Dialog pengelola antrean perbandingan (Queue for Comparison) dari File Explorer."""

    comparePairRequested = pyqtSignal(str, str)

    def __init__(self, db: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Comparison Queue — PyMerge Studio")
        self.resize(620, 360)
        self._db = db

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Item dalam antrean 'Queue for Comparison':"))

        self.list_widget = QListWidget(self)
        layout.addWidget(self.list_widget, 1)

        btn_row = QHBoxLayout()
        btn_add = QPushButton("Tambah File...", self)
        btn_add.clicked.connect(self._add_file)
        btn_compare = QPushButton("Bandingkan 2 Item Teratas", self)
        btn_compare.setObjectName("PrimaryActionButton")
        btn_compare.clicked.connect(self._compare_top_two)
        btn_clear = QPushButton("Kosongkan Antrean", self)
        btn_clear.clicked.connect(self._clear_all)
        btn_close = QPushButton("Tutup", self)
        btn_close.clicked.connect(self.accept)

        btn_row.addWidget(btn_add)
        btn_row.addWidget(btn_compare)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self._refresh()

    def _refresh(self) -> None:
        self.list_widget.clear()
        for row in self._db.get_queued_items():
            item = QListWidgetItem(f"[{row['item_type'].upper()}] {row['file_path']}  (ditambahkan: {row['added_at']})")
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            self.list_widget.addItem(item)

    def _add_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Pilih File untuk Antrean")
        if path:
            self._db.enqueue_item(path)
            self._refresh()

    def _compare_top_two(self) -> None:
        pair = self._db.pop_pair_from_queue()
        if pair is None:
            QMessageBox.information(self, "Antrean Kurang", "Minimal dibutuhkan 2 item dalam antrean.")
            return
        self._refresh()
        self.comparePairRequested.emit(pair[0], pair[1])
        self.accept()

    def _clear_all(self) -> None:
        self._db.clear_queue()
        self._refresh()


class ScmCompareDialog(QDialog):
    """Dialog pemilihan berkas kerja lokal dan revisi SCM (Git, SVN, Perforce, Mercurial, TFS)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Compare with Version Control Revision (SCM)")
        self.resize(520, 200)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        file_row = QHBoxLayout()
        self.edt_file = QLineEdit(self)
        btn_browse = QPushButton("Browse...", self)
        btn_browse.clicked.connect(self._browse_file)
        file_row.addWidget(self.edt_file, 1)
        file_row.addWidget(btn_browse)
        form.addRow("Working Copy File:", file_row)

        self.cmb_scm = QComboBox(self)
        self.cmb_scm.addItem("Auto-Detect SCM", None)
        for scm in ScmType:
            self.cmb_scm.addItem(scm.value.upper(), scm)
        form.addRow("SCM Provider:", self.cmb_scm)

        self.edt_revision = QLineEdit("HEAD", self)
        self.edt_revision.setPlaceholderText("Contoh: HEAD, HEAD~1, BASE, #have, T")
        form.addRow("Revision Spec:", self.edt_revision)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Pilih Berkas Repositori Lokal")
        if path:
            self.edt_file.setText(path)


class FolderTargetDialog(QDialog):
    """Dialog pemilihan Source (Folder Lokal / Arsip / URL Git - Read-Only) dan Target lokal (Editable)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Folder / Git Repository Comparison — PyMerge Studio")
        self.resize(620, 210)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        # Source (Folder Lokal / Arsip / URL Git - Strictly Read-Only)
        src_row = QHBoxLayout()
        self.edt_source = QLineEdit(self)
        self.edt_source.setPlaceholderText("Path folder lokal ATAU https://github.com/org/repo/tree/main")
        btn_src = QPushButton("Browse...", self)
        btn_src.clicked.connect(self._browse_source)
        src_row.addWidget(self.edt_source, 1)
        src_row.addWidget(btn_src)
        form.addRow("Source (Read-Only / Git URL):", src_row)

        # Branch opsional (otomatis terdeteksi dari URL Git Source jika kosong)
        self.edt_branch = QLineEdit(self)
        self.edt_branch.setPlaceholderText("Opsional (otomatis dideteksi dari URL /tree/<branch> atau #branch)")
        form.addRow("Branch (Khusus Git Source):", self.edt_branch)

        # Target (Lokal - Editable)
        dst_row = QHBoxLayout()
        self.edt_target = QLineEdit(self)
        btn_dst = QPushButton("Browse...", self)
        btn_dst.clicked.connect(self._browse_target)
        dst_row.addWidget(self.edt_target, 1)
        dst_row.addWidget(btn_dst)
        form.addRow("Target (Lokal - Editable):", dst_row)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_source(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Pilih Folder Source (Read-Only)")
        if path:
            self.edt_source.setText(path)

    def _browse_target(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Pilih Folder Target (Lokal - Editable)")
        if path:
            self.edt_target.setText(path)


class MainWindow(QMainWindow):
    """Jendela utama PyMerge Studio dengan manajemen tab sesi, RibbonBar, dan ekspor laporan."""

    def __init__(
        self,
        db: DatabaseManager | None = None,
        merge_output_path: str | None = None,
    ) -> None:
        super().__init__()
        self.db = db or DatabaseManager()
        self._merge_output_path = merge_output_path
        self._doc_parser = DocumentParser()
        self._exporter = ReportExporter()
        self._scm_client = ScmClient()
        self._win_explorer = WindowsExplorerIntegrator()
        self._thread_pool = QThreadPool.globalInstance()

        self._is_dark: bool = self.db.get_setting("theme", "dark").lower() == "dark"

        self.setWindowTitle("PyMerge Studio — File & Folder Comparison / Merge Suite")
        self.resize(1420, 880)

        self._build_ui()
        self._apply_theme(self._is_dark)
        ScmClient().cleanup_stale_temp_dirs(max_age_hours=24.0)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.ribbon = RibbonBar(self)
        self._connect_ribbon_signals()
        main_layout.addWidget(self.ribbon)

        self.session_tabs = QTabWidget(self)
        self.session_tabs.setTabsClosable(True)
        self.session_tabs.setMovable(True)
        self.session_tabs.tabCloseRequested.connect(self._close_tab)
        self.session_tabs.currentChanged.connect(self._on_active_tab_changed)
        main_layout.addWidget(self.session_tabs, 1)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("PyMerge Studio siap. Pilih sesi perbandingan dari Ribbon Toolbar.")

    def _connect_ribbon_signals(self) -> None:
        r = self.ribbon
        r.newTwoWayRequested.connect(self.prompt_new_two_way)
        r.newThreeWayRequested.connect(self.prompt_new_three_way)
        r.newFolderCompareRequested.connect(self.prompt_new_folder_compare)
        r.newMediaCompareRequested.connect(self.prompt_new_media_compare)

        r.saveLeftRequested.connect(lambda: self._save_active_pane("left"))
        r.saveCenterRequested.connect(lambda: self._save_active_pane("center"))
        r.saveRightRequested.connect(lambda: self._save_active_pane("right"))
        r.refreshRequested.connect(self._refresh_active_tab)

        r.prevChangeRequested.connect(self._nav_prev)
        r.nextChangeRequested.connect(self._nav_next)
        r.collapseBlockRequested.connect(lambda: self._with_diff_editor(lambda v: v.collapse_current_block()))
        r.expandBlockRequested.connect(lambda: self._with_diff_editor(lambda v: v.expand_current_block()))
        r.collapseAllUnchangedRequested.connect(lambda: self._with_diff_editor(lambda v: v.collapse_all_unchanged()))
        r.expandAllRequested.connect(lambda: self._with_diff_editor(lambda v: v.expand_all()))

        r.autoMergeRequested.connect(lambda: self._with_diff_editor(lambda v: v.auto_merge_to_common_ancestor()))
        r.copyLeftToRightRequested.connect(lambda: self._with_diff_editor(lambda v: v.copy_current_hunk("left_to_right")))
        r.copyRightToLeftRequested.connect(lambda: self._with_diff_editor(lambda v: v.copy_current_hunk("right_to_left")))
        r.addSyncLinkRequested.connect(self._add_sync_link)
        r.clearSyncLinksRequested.connect(lambda: self._with_diff_editor(lambda v: v.clear_sync_links()))
        r.syncFolderToSourceRequested.connect(self._sync_active_folder)
        r.toggleSplitFolderViewToggled.connect(self._toggle_folder_split_view)

        r.ignoreWhitespaceToggled.connect(lambda _: self._broadcast_filter_config())
        r.ignoreBlankLinesToggled.connect(lambda _: self._broadcast_filter_config())
        r.ignoreCaseToggled.connect(lambda _: self._broadcast_filter_config())
        r.regexFiltersRequested.connect(self._open_regex_dialog)

        r.exportHtmlRequested.connect(lambda: self._export_report("html"))
        r.exportSlideshowRequested.connect(lambda: self._export_report("slideshow"))
        r.exportXmlRequested.connect(lambda: self._export_report("xml"))
        r.exportUnixDiffRequested.connect(lambda: self._export_report("unix"))

        r.scmCompareRequested.connect(self._open_scm_dialog)
        r.queueManagerRequested.connect(self._open_queue_dialog)
        r.registerExplorerRequested.connect(self._register_windows_explorer)
        r.configureGitRequested.connect(self._configure_git_tool)
        r.toggleThemeRequested.connect(self._toggle_theme)

    def _build_current_filter_config(self) -> FilterConfig:
        enabled_presets = self.db.get_regex_presets(only_enabled=True)
        rules = [
            RegexFilterRule(
                name=p.name,
                pattern=p.pattern,
                replacement=p.replacement,
                enabled=p.is_enabled,
                description=p.description,
            )
            for p in enabled_presets
        ]
        return FilterConfig(
            ignore_whitespace=self.ribbon.btn_ignore_ws.isChecked(),
            ignore_blank_lines=self.ribbon.btn_ignore_blank.isChecked(),
            ignore_case=self.ribbon.btn_ignore_case.isChecked(),
            ignore_line_endings=True,
            regex_rules=rules,
        )

    def _broadcast_filter_config(self) -> None:
        cfg = self._build_current_filter_config()
        for idx in range(self.session_tabs.count()):
            widget = self.session_tabs.widget(idx)
            if isinstance(widget, DiffEditorView):
                widget.set_filter_config(cfg)
            elif isinstance(widget, FolderCompareView):
                widget.set_filter_config(cfg)

    def _apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        self.setStyleSheet(DARK_QSS if is_dark else LIGHT_QSS)
        self.db.set_setting("theme", "dark" if is_dark else "light")
        for idx in range(self.session_tabs.count()):
            w = self.session_tabs.widget(idx)
            if isinstance(w, (DiffEditorView, FolderCompareView, MediaCompareView)):
                w.set_theme(is_dark)

    def _toggle_theme(self) -> None:
        self._apply_theme(not self._is_dark)

    def _add_session_tab(
        self,
        widget: QWidget,
        title: str,
        *,
        closable: bool = False,
    ) -> int:
        """Menambahkan tab sesi; hapus tombol × jika tab dikunci."""
        widget.setProperty("tab_closable", closable)
        idx = self.session_tabs.addTab(widget, title)
        if not closable:
            tab_bar = self.session_tabs.tabBar()
            tab_bar.setTabButton(idx, QTabBar.ButtonPosition.RightSide, None)
            tab_bar.setTabButton(idx, QTabBar.ButtonPosition.LeftSide, None)
        self.session_tabs.setCurrentIndex(idx)
        return idx

    def _open_file_tab_from_folder(self, left_path: str, right_path: str) -> None:
        """Membuka tab hasil double-click dari FolderCompareView (boleh di-close)."""
        self.open_two_way_paths(left_path, right_path, closable=True)

    def _close_tab(self, index: int) -> None:
        widget = self.session_tabs.widget(index)
        if widget is None or not bool(widget.property("tab_closable")):
            return
        if isinstance(widget, FolderCompareView):
            widget.cleanup_temp_git()
        self.session_tabs.removeTab(index)
        widget.deleteLater()

    def _on_active_tab_changed(self, index: int) -> None:
        widget = self.session_tabs.widget(index)
        if isinstance(widget, DiffEditorView):
            widget.recompute_diff()

    def _with_diff_editor(self, fn: Callable[[DiffEditorView], object]) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, DiffEditorView):
            fn(w)
        elif isinstance(w, FolderCompareView) and w.embedded_stack.currentWidget() is w.embedded_diff_editor:
            fn(w.embedded_diff_editor)

    def _add_sync_link(self) -> None:
        def _do(view: DiffEditorView) -> None:
            try:
                view.add_sync_link_at_cursors()
            except ValueError as exc:
                QMessageBox.warning(self, "Sync Anchor Tidak Valid", str(exc))

        self._with_diff_editor(_do)

    def _nav_next(self) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, (DiffEditorView, FolderCompareView, MediaCompareView)):
            w.navigate_next_change() if hasattr(w, "navigate_next_change") else w.navigate_next_diff()  # type: ignore[union-attr]

    def _nav_prev(self) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, (DiffEditorView, FolderCompareView, MediaCompareView)):
            w.navigate_prev_change() if hasattr(w, "navigate_prev_change") else w.navigate_prev_diff()  # type: ignore[union-attr]

    def _refresh_active_tab(self) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, DiffEditorView):
            w.recompute_diff()
        elif isinstance(w, FolderCompareView):
            w.rescan()

    def _save_active_pane(self, which: str) -> None:
        w = self.session_tabs.currentWidget()
        target_editor: DiffEditorView | None = None
        if isinstance(w, DiffEditorView):
            target_editor = w
        elif isinstance(w, FolderCompareView) and w.embedded_stack.currentWidget() is w.embedded_diff_editor:
            target_editor = w.embedded_diff_editor

        if target_editor is None:
            return

        try:
            saved_path = target_editor.save_pane_to_disk(which)
            self.status_bar.showMessage(f"Berhasil menyimpan ke: {saved_path}")
        except PermissionError as exc:
            self.status_bar.showMessage(str(exc))
            QMessageBox.information(self, "Panel Read-Only", str(exc))
        except ValueError as exc:
            # Jika belum memiliki path disk (misal sesi kosong), minta lokasi Save As
            save_path, _ = QFileDialog.getSaveFileName(self, f"Simpan Panel {which.title()}")
            if save_path:
                if which == "left":
                    target_editor.left_path = save_path
                elif which == "center":
                    target_editor.center_path = save_path
                else:
                    target_editor.right_path = save_path
                try:
                    saved = target_editor.save_pane_to_disk(which)
                    self.status_bar.showMessage(f"Berhasil menyimpan ke: {saved}")
                except Exception as inner_exc:  # noqa: BLE001
                    QMessageBox.critical(self, "Gagal Menyimpan", str(inner_exc))
            else:
                self.status_bar.showMessage(str(exc))

    def open_two_way_paths(
        self,
        left_path: str,
        right_path: str,
        closable: bool = False,
    ) -> None:
        """Membuka perbandingan dua berkas atau dua folder secara otomatis sesuai tipe input."""
        if (
            ScmClient.is_git_url(left_path)
            or Path(left_path).is_dir()
            or FolderScanner.is_archive_path(left_path)
        ) and (Path(right_path).is_dir() or FolderScanner.is_archive_path(right_path)):
            self.open_folder_comparison(left_path, right_path, closable=closable)
            return

        kind = DocumentParser.detect_kind(left_path)
        if kind == DocumentKind.IMAGE or DocumentParser.detect_kind(right_path) == DocumentKind.IMAGE:
            media_view = MediaCompareView(self)
            media_view.set_theme(self._is_dark)
            media_view.statusMessageChanged.connect(self.status_bar.showMessage)
            title = f"Img: {Path(left_path).name} ↔ {Path(right_path).name}"
            self._add_session_tab(media_view, title, closable=closable)
            media_view.load_images(left_path, right_path, Path(left_path).name, Path(right_path).name)
            self.db.add_session("image", left_path, right_path, title=title)
            return

        if kind == DocumentKind.BINARY or DocumentParser.detect_kind(right_path) == DocumentKind.BINARY:
            media_view = MediaCompareView(self)
            media_view.set_theme(self._is_dark)
            media_view.statusMessageChanged.connect(self.status_bar.showMessage)
            title = f"Hex: {Path(left_path).name} ↔ {Path(right_path).name}"
            self._add_session_tab(media_view, title, closable=closable)
            media_view.load_binaries(left_path, right_path)
            self.db.add_session("binary", left_path, right_path, title=title)
            return

        # Ekstraksi teks / dokumen kantor / PDF di QThreadPool agar UI tetap responsif
        self.status_bar.showMessage("Mengekstrak konten dokumen untuk perbandingan...")

        def _parse_both() -> tuple[ParsedDocument, ParsedDocument]:
            return self._doc_parser.parse(left_path), self._doc_parser.parse(right_path)

        task = _MainAsyncTask(_parse_both)
        task.signals.finished.connect(
            lambda pair, can_close=closable: self._on_two_way_docs_parsed(
                left_path, right_path, pair, closable=can_close  # type: ignore[arg-type]
            )
        )
        task.signals.failed.connect(lambda err: QMessageBox.critical(self, "Error Membaca File", err))
        self._thread_pool.start(task)

    def _on_two_way_docs_parsed(
        self,
        left_path: str,
        right_path: str,
        pair: tuple[ParsedDocument, ParsedDocument],
        closable: bool = False,
    ) -> None:
        p_left, p_right = pair
        right_is_ro = ("::" in right_path) or FolderScanner.is_archive_path(right_path)
        editor_view = DiffEditorView(
            mode="two_way",
            read_only_left=True,
            read_only_right=right_is_ro,
            parent=self,
        )
        editor_view.set_theme(self._is_dark)
        editor_view.set_filter_config(self._build_current_filter_config())
        editor_view.statusMessageChanged.connect(self.status_bar.showMessage)

        l_note = f" ({p_left.metadata_note})" if p_left.metadata_note else ""
        r_note = f" ({p_right.metadata_note})" if p_right.metadata_note else ""

        title = f"{Path(left_path.split('::')[-1]).name} ↔ {Path(right_path.split('::')[-1]).name}"
        self._add_session_tab(editor_view, title, closable=closable)

        editor_view.load_two_way(
            left_text=p_left.text,
            right_text=p_right.text,
            left_label=f"{Path(left_path).name}{l_note}",
            right_label=f"{Path(right_path).name}{r_note}",
            left_path=left_path,
            right_path=right_path,
        )
        self.db.add_session("file_2way", left_path, right_path, title=title)

    def open_three_way_paths(
        self,
        left_path: str,
        base_path: str,
        right_path: str,
        output_path: str | None = None,
    ) -> None:
        """Membuka perbandingan & penggabungan Three-Way dengan Common Ancestor di tengah."""
        if output_path:
            self._merge_output_path = output_path

        self.status_bar.showMessage("Memuat berkas Three-Way Merge...")

        def _parse_three() -> tuple[ParsedDocument, ParsedDocument, ParsedDocument]:
            return (
                self._doc_parser.parse(left_path),
                self._doc_parser.parse(base_path),
                self._doc_parser.parse(right_path),
            )

        task = _MainAsyncTask(_parse_three)
        task.signals.finished.connect(
            lambda triple: self._on_three_way_docs_parsed(left_path, base_path, right_path, triple)  # type: ignore[arg-type]
        )
        task.signals.failed.connect(lambda err: QMessageBox.critical(self, "Error Three-Way Merge", err))
        self._thread_pool.start(task)

    def _on_three_way_docs_parsed(
        self,
        left_path: str,
        base_path: str,
        right_path: str,
        triple: tuple[ParsedDocument, ParsedDocument, ParsedDocument],
    ) -> None:
        p_l, p_b, p_r = triple
        editor_view = DiffEditorView(mode="three_way", parent=self)
        editor_view.set_theme(self._is_dark)
        editor_view.set_filter_config(self._build_current_filter_config())
        editor_view.statusMessageChanged.connect(self.status_bar.showMessage)

        title = f"3-Way: {Path(base_path).name}"
        self._add_session_tab(editor_view, title, closable=False)

        target_center_save = self._merge_output_path or base_path
        editor_view.load_three_way(
            left_text=p_l.text,
            base_text=p_b.text,
            right_text=p_r.text,
            left_label=f"Left: {Path(left_path).name}",
            base_label=f"Common Ancestor: {Path(target_center_save).name}",
            right_label=f"Right: {Path(right_path).name}",
            left_path=left_path,
            center_path=target_center_save,
            right_path=right_path,
        )
        self.db.add_session("file_3way", left_path, right_path, center_path=base_path, title=title)

    def open_folder_comparison(
        self,
        source_dir: str,
        target_dir: str,
        source_branch: str | None = None,
        closable: bool = False,
    ) -> None:
        """Membuka tab perbandingan folder / arsip .zip/.tar / URL Git remote pada panel Source."""
        folder_view = FolderCompareView(self)
        folder_view.set_theme(self._is_dark)
        folder_view.set_filter_config(self._build_current_filter_config())
        folder_view.set_split_view_enabled(self.ribbon.btn_split_folder.isChecked())
        folder_view.statusMessageChanged.connect(self.status_bar.showMessage)
        folder_view.openFileTabRequested.connect(self._open_file_tab_from_folder)

        source_name = (
            source_dir.rstrip("/").split("/")[-1]
            if ScmClient.is_git_url(source_dir)
            else Path(source_dir).name
        )
        title = f"Folder: {source_name} ↔ {Path(target_dir).name}"
        self._add_session_tab(folder_view, title, closable=closable)
        folder_view.load_folders(source_dir, target_dir, source_branch=source_branch)
        self.db.add_session("folder", source_dir, target_dir, title=title)

    def prompt_new_two_way(self) -> None:
        left, _ = QFileDialog.getOpenFileName(self, "Pilih File Kiri (Source - Read-Only)")
        if not left:
            return
        right, _ = QFileDialog.getOpenFileName(self, "Pilih File Kanan (Target - Editable)")
        if not right:
            return
        self.open_two_way_paths(left, right)

    def prompt_new_three_way(self) -> None:
        left, _ = QFileDialog.getOpenFileName(self, "Pilih File Kiri (Mine / Local)")
        if not left:
            return
        base, _ = QFileDialog.getOpenFileName(self, "Pilih File Common Ancestor (Base)")
        if not base:
            return
        right, _ = QFileDialog.getOpenFileName(self, "Pilih File Kanan (Theirs / Remote)")
        if not right:
            return
        self.open_three_way_paths(left, base, right)

    def prompt_new_folder_compare(self) -> None:
        dlg = FolderTargetDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        src = dlg.edt_source.text().strip()
        dst = dlg.edt_target.text().strip()
        branch = dlg.edt_branch.text().strip() or None
        if not src or not dst:
            return
        self.open_folder_comparison(src, dst, source_branch=branch)

    def prompt_new_media_compare(self) -> None:
        left, _ = QFileDialog.getOpenFileName(self, "Pilih Gambar / File Biner Kiri")
        if not left:
            return
        right, _ = QFileDialog.getOpenFileName(self, "Pilih Gambar / File Biner Kanan")
        if not right:
            return
        self.open_two_way_paths(left, right)

    def _sync_active_folder(self) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, FolderCompareView):
            w.execute_one_way_sync()
        else:
            QMessageBox.information(self, "Folder Sync", "Aktifkan tab Folder Comparison terlebih dahulu.")

    def _toggle_folder_split_view(self, enabled: bool) -> None:
        w = self.session_tabs.currentWidget()
        if isinstance(w, FolderCompareView):
            w.set_split_view_enabled(enabled)

    def _open_regex_dialog(self) -> None:
        dlg = RegexPresetsDialog(self.db, self)
        dlg.exec()
        self._broadcast_filter_config()

    def _open_queue_dialog(self) -> None:
        dlg = QueueManagerDialog(self.db, self)
        dlg.comparePairRequested.connect(self.open_two_way_paths)
        dlg.exec()

    def _open_scm_dialog(self) -> None:
        dlg = ScmCompareDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        file_path = dlg.edt_file.text().strip()
        revision = dlg.edt_revision.text().strip() or "HEAD"
        scm_type = dlg.cmb_scm.currentData()
        if not file_path:
            return

        self.status_bar.showMessage(f"Mengambil revisi {revision} dari SCM...")

        def _fetch_scm() -> tuple[str, str, str]:
            rev_info = self._scm_client.get_file_at_revision(file_path, revision=revision, scm_type=scm_type)
            local_doc = self._doc_parser.parse(file_path)
            return rev_info.content, local_doc.text, f"{rev_info.scm_type.value.upper()}@{rev_info.revision_label}"

        task = _MainAsyncTask(_fetch_scm)
        task.signals.finished.connect(
            lambda data: self._on_scm_fetched(file_path, data)  # type: ignore[arg-type]
        )
        task.signals.failed.connect(lambda err: QMessageBox.critical(self, "SCM Error", err))
        self._thread_pool.start(task)

    def _on_scm_fetched(self, local_path: str, data: tuple[str, str, str]) -> None:
        rev_text, local_text, rev_label = data
        editor = DiffEditorView(
            mode="two_way",
            read_only_left=True,
            read_only_right=False,
            parent=self,
        )
        editor.set_theme(self._is_dark)
        editor.set_filter_config(self._build_current_filter_config())
        editor.statusMessageChanged.connect(self.status_bar.showMessage)

        title = f"SCM: {Path(local_path).name} ({rev_label})"
        self._add_session_tab(editor, title, closable=False)
        editor.load_two_way(
            left_text=rev_text,
            right_text=local_text,
            left_label=f"Repository ({rev_label})",
            right_label=f"Working Copy: {Path(local_path).name}",
            left_path=None,
            right_path=local_path,
        )

    def _register_windows_explorer(self) -> None:
        try:
            self._win_explorer.register_context_menu()
            QMessageBox.information(
                self,
                "Windows 11 Context Menu Terdaftar",
                "Menu 'Compare with PyMerge Studio' dan 'Queue for Comparison' berhasil ditambahkan ke "
                "HKEY_CURRENT_USER (tanpa hak Administrator).",
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Registrasi Windows Explorer", str(exc))

    def _configure_git_tool(self) -> None:
        try:
            main_script = Path(__file__).resolve().parents[1] / "main.py"
            cmds = self._scm_client.configure_git_global(sys.executable, main_script)
            QMessageBox.information(
                self,
                "Integrasi Git Berhasil",
                "PyMerge Studio telah dikonfigurasi sebagai git difftool & mergetool global:\n\n"
                + "\n".join(cmds),
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Gagal Konfigurasi Git", str(exc))

    def _export_report(self, fmt: str) -> None:
        w = self.session_tabs.currentWidget()
        editor: DiffEditorView | None = None
        if isinstance(w, DiffEditorView):
            editor = w
        elif isinstance(w, FolderCompareView) and w.embedded_stack.currentWidget() is w.embedded_diff_editor:
            editor = w.embedded_diff_editor

        if editor is None:
            QMessageBox.information(self, "Ekspor Laporan", "Buka sesi perbandingan teks/dokumen terlebih dahulu.")
            return

        diff_res = editor.get_diff_result()
        if diff_res is None:
            return

        ext_map = {
            "html": ("HTML Report (*.html)", "pymerge_report.html"),
            "slideshow": ("HTML Interactive Slideshow (*.html)", "pymerge_slideshow.html"),
            "xml": ("XML Diff Report (*.xml)", "pymerge_report.xml"),
            "unix": ("UNIX Unified Diff (*.patch *.diff)", "pymerge_changes.patch"),
        }
        filter_str, default_name = ext_map[fmt]
        out_path, _ = QFileDialog.getSaveFileName(self, "Simpan Laporan Perbandingan", default_name, filter_str)
        if not out_path:
            return

        left_lbl = editor.lbl_left_header.text()
        right_lbl = editor.lbl_right_header.text()

        try:
            if fmt == "html":
                self._exporter.export_html(diff_res, left_lbl, right_lbl, output_path=out_path)
            elif fmt == "slideshow":
                if not isinstance(diff_res, TwoWayDiffResult):
                    QMessageBox.warning(self, "HTML Slideshow", "Mode Slideshow mendukung perbandingan Two-Way.")
                    return
                self._exporter.export_html_slideshow(diff_res, left_lbl, right_lbl, output_path=out_path)
            elif fmt == "xml":
                if not isinstance(diff_res, TwoWayDiffResult):
                    QMessageBox.warning(self, "XML Export", "Ekspor XML mendukung perbandingan Two-Way.")
                    return
                self._exporter.export_xml(diff_res, left_lbl, right_lbl, output_path=out_path)
            elif fmt == "unix":
                self._exporter.export_unified_diff(
                    editor.get_clean_text("left"),
                    editor.get_clean_text("right"),
                    left_label=left_lbl,
                    right_label=right_lbl,
                    output_path=out_path,
                )
            self.status_bar.showMessage(f"Laporan berhasil diekspor ke: {out_path}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Gagal Mengekspor Laporan", str(exc))

    def closeEvent(self, event: QCloseEvent) -> None:
        # Bersihkan seluruh folder temp Git dari tab FolderCompareView yang masih terbuka
        for idx in range(self.session_tabs.count()):
            w = self.session_tabs.widget(idx)
            if isinstance(w, FolderCompareView):
                w.cleanup_temp_git()

        # Simpan otomatis hasil panel tengah jika dijalankan sebagai Git mergetool (-o $MERGED)
        if self._merge_output_path:
            for idx in range(self.session_tabs.count()):
                w = self.session_tabs.widget(idx)
                if isinstance(w, DiffEditorView) and w.mode == "three_way":
                    Path(self._merge_output_path).write_text(
                        w.get_clean_text("center"),
                        encoding="utf-8",
                    )
                    break
        super().closeEvent(event)