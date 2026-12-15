"""2-way Folder Comparison and One-Way Sync UI widget."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.filters import FilterConfig
from core.folder_diff import (
    DEFAULT_IGNORED_NAMES,
    FolderDiffEngine,
    FolderDiffEntry,
    FolderDiffResult,
)


class FolderCompareWidget(QWidget):
    """Side-by-side folder diff view with filtering, file drill-down, and Target -> Source copy."""

    file_pair_activated = pyqtSignal(Path, Path)
    status_message = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = FolderDiffEngine()
        self.filter_config = FilterConfig()
        self.source_folder: Path | None = None
        self.target_folder: Path | None = None
        self.current_result: FolderDiffResult | None = None
        self._current_theme: str = "dark"

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Dual Folder Picker Header
        header_bar = QWidget(self)
        header_bar.setObjectName("PaneHeaderBar")
        header_layout = QHBoxLayout(header_bar)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(8)

        src_badge = QLabel("SOURCE FOLDER")
        src_badge.setObjectName("SourceRoleBadge")
        header_layout.addWidget(src_badge)

        self.src_folder_edit = QLineEdit()
        self.src_folder_edit.setReadOnly(True)
        self.src_folder_edit.setPlaceholderText("Select Source directory...")
        header_layout.addWidget(self.src_folder_edit, stretch=1)

        src_browse_btn = QPushButton("Browse...")
        src_browse_btn.clicked.connect(lambda: self.choose_source_folder())
        header_layout.addWidget(src_browse_btn)

        tgt_badge = QLabel("TARGET FOLDER")
        tgt_badge.setObjectName("TargetRoleBadge")
        header_layout.addWidget(tgt_badge)

        self.tgt_folder_edit = QLineEdit()
        self.tgt_folder_edit.setReadOnly(True)
        self.tgt_folder_edit.setPlaceholderText("Select Target directory...")
        header_layout.addWidget(self.tgt_folder_edit, stretch=1)

        tgt_browse_btn = QPushButton("Browse...")
        tgt_browse_btn.clicked.connect(lambda: self.choose_target_folder())
        header_layout.addWidget(tgt_browse_btn)

        self.rescan_btn = QPushButton("Rescan")
        self.rescan_btn.setObjectName("PrimaryButton")
        self.rescan_btn.clicked.connect(self.refresh_comparison)
        header_layout.addWidget(self.rescan_btn)

        root.addWidget(header_bar)

        # 2. Filter & One-Way Sync Toolbar
        filter_bar = QWidget(self)
        filter_bar.setObjectName("PaneHeaderBar")
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(10, 6, 10, 6)
        filter_layout.setSpacing(10)

        self.chk_modified = QCheckBox("Modified")
        self.chk_modified.setChecked(True)
        self.chk_modified.toggled.connect(self._render_entries)

        self.chk_only_target = QCheckBox("Only in Target")
        self.chk_only_target.setChecked(True)
        self.chk_only_target.toggled.connect(self._render_entries)

        self.chk_only_source = QCheckBox("Only in Source")
        self.chk_only_source.setChecked(True)
        self.chk_only_source.toggled.connect(self._render_entries)

        self.chk_identical = QCheckBox("Identical")
        self.chk_identical.setChecked(False)
        self.chk_identical.toggled.connect(self._render_entries)

        filter_layout.addWidget(self.chk_modified)
        filter_layout.addWidget(self.chk_only_target)
        filter_layout.addWidget(self.chk_only_source)
        filter_layout.addWidget(self.chk_identical)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter relative path...")
        self.search_edit.setMaximumWidth(220)
        self.search_edit.textChanged.connect(self._render_entries)
        filter_layout.addWidget(self.search_edit)

        self.ignore_edit = QLineEdit(", ".join(sorted(DEFAULT_IGNORED_NAMES)))
        self.ignore_edit.setToolTip("Comma-separated folder/file names to ignore")
        self.ignore_edit.setMaximumWidth(220)
        filter_layout.addWidget(self.ignore_edit)

        filter_layout.addStretch(1)

        self.open_diff_btn = QPushButton("Open File Diff")
        self.open_diff_btn.setToolTip("Open selected modified file in 2-Way File Diff editor")
        self.open_diff_btn.clicked.connect(self._open_selected_pair)
        filter_layout.addWidget(self.open_diff_btn)

        self.copy_selected_btn = QPushButton("⇐ Copy to Source")
        self.copy_selected_btn.setToolTip("Copy selected Target file(s) into Source folder")
        self.copy_selected_btn.clicked.connect(self._copy_selected_to_source)
        filter_layout.addWidget(self.copy_selected_btn)

        self.sync_all_btn = QPushButton("⇇ Sync All (Target → Source)")
        self.sync_all_btn.setToolTip("Copy all Modified and Only-in-Target files into Source folder")
        self.sync_all_btn.clicked.connect(self._sync_all_to_source)
        filter_layout.addWidget(self.sync_all_btn)

        root.addWidget(filter_bar)

        # 3. Comparison Results Tree
        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(
            [
                "Relative Path",
                "Status",
                "Source Size",
                "Target Size",
                "Source Modified",
                "Target Modified",
            ]
        )
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setAlternatingRowColors(False)
        self.tree.setRootIsDecorated(False)
        self.tree.setSortingEnabled(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 6):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        root.addWidget(self.tree, stretch=1)

        # 4. Summary Bar
        self.summary_lbl = QLabel(
            "Select Source and Target folders to compare. Double-click any modified file to open 2-Way File Diff."
        )
        self.summary_lbl.setContentsMargins(10, 6, 10, 6)
        root.addWidget(self.summary_lbl)

    def set_theme(self, theme_name: str) -> None:
        self._current_theme = theme_name
        self._render_entries()

    def set_filter_config(self, config: FilterConfig) -> None:
        self.filter_config = config
        if self.source_folder and self.target_folder:
            self.refresh_comparison()

    def choose_both_folders(self) -> bool:
        if not self.choose_source_folder(auto_refresh=False):
            return False
        return self.choose_target_folder(auto_refresh=True)

    def choose_source_folder(self, auto_refresh: bool = True) -> bool:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Source Folder (Editable Destination)",
            str(self.source_folder) if self.source_folder else str(Path.home()),
        )
        if not chosen:
            return False
        self.source_folder = Path(chosen).resolve()
        self.src_folder_edit.setText(str(self.source_folder))
        if auto_refresh and self.target_folder:
            self.refresh_comparison()
        return True

    def choose_target_folder(self, auto_refresh: bool = True) -> bool:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Target Folder (Reference Source)",
            str(self.target_folder) if self.target_folder else str(Path.home()),
        )
        if not chosen:
            return False
        self.target_folder = Path(chosen).resolve()
        self.tgt_folder_edit.setText(str(self.target_folder))
        if auto_refresh and self.source_folder:
            self.refresh_comparison()
        return True

    def open_folders(self, source_dir: Path, target_dir: Path) -> None:
        self.source_folder = source_dir.resolve()
        self.target_folder = target_dir.resolve()
        self.src_folder_edit.setText(str(self.source_folder))
        self.tgt_folder_edit.setText(str(self.target_folder))
        self.refresh_comparison()

    def refresh_comparison(self) -> None:
        if self.source_folder is None or self.target_folder is None:
            return
        if not self.source_folder.is_dir() or not self.target_folder.is_dir():
            QMessageBox.warning(
                self,
                "Invalid Directory",
                "Both Source and Target must be valid directories.",
            )
            return

        ignored = {
            part.strip()
            for part in self.ignore_edit.text().split(",")
            if part.strip()
        }
        self.engine.ignored_names = ignored
        self.current_result = self.engine.compare_folders(
            self.source_folder,
            self.target_folder,
            filter_config=self.filter_config,
        )
        self._render_entries()

        st = self.current_result.stats
        summary = (
            f"Folder Diff: {st.total_files} total  |  "
            f"~{st.modified_files} modified  |  "
            f"+{st.only_target_files} only in Target  |  "
            f"-{st.only_source_files} only in Source  |  "
            f"={st.identical_files} identical"
        )
        self.summary_lbl.setText(summary)
        self.status_message.emit(summary)

    @staticmethod
    def _fmt_size(size: int | None) -> str:
        if size is None:
            return "—"
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        return f"{size / (1024 * 1024):.2f} MB"

    @staticmethod
    def _fmt_mtime(mtime: float | None) -> str:
        if mtime is None:
            return "—"
        return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")

    def _status_color(self, status: str) -> QColor:
        is_dark = self._current_theme == "dark"
        if status == "modified":
            return QColor("#F59E0B" if is_dark else "#B45309")
        if status == "only_target":
            return QColor("#3FB950" if is_dark else "#15803D")
        if status == "only_source":
            return QColor("#F85149" if is_dark else "#B91C1C")
        return QColor("#8B949E" if is_dark else "#6B7280")

    def _render_entries(self) -> None:
        self.tree.clear()
        if self.current_result is None:
            return

        query = self.search_edit.text().strip().lower()
        allowed_statuses: set[str] = set()
        if self.chk_modified.isChecked():
            allowed_statuses.add("modified")
        if self.chk_only_target.isChecked():
            allowed_statuses.add("only_target")
        if self.chk_only_source.isChecked():
            allowed_statuses.add("only_source")
        if self.chk_identical.isChecked():
            allowed_statuses.add("identical")

        status_labels = {
            "modified": "Modified",
            "only_target": "Only in Target",
            "only_source": "Only in Source",
            "identical": "Identical",
        }

        self.tree.setSortingEnabled(False)
        for entry in self.current_result.entries:
            if entry.status not in allowed_statuses:
                continue
            if query and query not in entry.rel_path.lower():
                continue

            item = QTreeWidgetItem(
                [
                    entry.rel_path,
                    status_labels[entry.status],
                    self._fmt_size(entry.source_size),
                    self._fmt_size(entry.target_size),
                    self._fmt_mtime(entry.source_mtime),
                    self._fmt_mtime(entry.target_mtime),
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            brush = QBrush(self._status_color(entry.status))
            item.setForeground(0, brush)
            item.setForeground(1, brush)
            self.tree.addTopLevelItem(item)
        self.tree.setSortingEnabled(True)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        entry: FolderDiffEntry | None = item.data(0, Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        if entry.source_path and entry.target_path:
            if entry.is_binary:
                QMessageBox.information(
                    self,
                    "Binary File",
                    f"'{entry.rel_path}' is a binary file and cannot be opened in the text diff editor.",
                )
                return
            self.file_pair_activated.emit(entry.source_path, entry.target_path)
        elif entry.target_path and self.source_folder:
            reply = QMessageBox.question(
                self,
                "File Only in Target",
                f"'{entry.rel_path}' does not exist in Source yet.\nCopy it from Target to Source now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.engine.copy_target_to_source(self.source_folder, entry)
                self.refresh_comparison()

    def _open_selected_pair(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            return
        self._on_item_double_clicked(items[0], 0)

    def _copy_selected_to_source(self) -> None:
        if self.source_folder is None:
            return
        items = self.tree.selectedItems()
        copyable: list[FolderDiffEntry] = []
        for item in items:
            entry: FolderDiffEntry | None = item.data(0, Qt.ItemDataRole.UserRole)
            if entry and entry.status in {"modified", "only_target"} and entry.target_path:
                copyable.append(entry)

        if not copyable:
            QMessageBox.information(
                self,
                "Nothing to Copy",
                "Select one or more 'Modified' or 'Only in Target' files to copy into Source.",
            )
            return

        reply = QMessageBox.question(
            self,
            "Copy Target → Source",
            f"Copy/overwrite {len(copyable)} file(s) from Target into Source?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        for entry in copyable:
            self.engine.copy_target_to_source(self.source_folder, entry)
        self.refresh_comparison()

    def _sync_all_to_source(self) -> None:
        if self.source_folder is None or self.current_result is None:
            return
        targets = [
            e
            for e in self.current_result.entries
            if e.status in {"modified", "only_target"} and e.target_path is not None
        ]
        if not targets:
            QMessageBox.information(self, "Up to Date", "No incoming changes from Target folder.")
            return

        reply = QMessageBox.question(
            self,
            "Sync All (Target → Source)",
            f"Copy/overwrite all {len(targets)} changed/new file(s) from Target into Source?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        for entry in targets:
            self.engine.copy_target_to_source(self.source_folder, entry)
        self.refresh_comparison()
