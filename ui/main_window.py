"""Main application window with modern ribbon toolbar, File/Folder Compare tabs, and SQLite snapshots."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.diff_engine import DiffEngine, DiffResult
from core.filters import FilterConfig, validate_regex
from core.storage import SnapshotRecord, StorageManager
from ui.diff_editor import DiffEditorWidget
from ui.folder_diff_widget import FolderCompareWidget

SAMPLE_SOURCE_CODE = '''"""Payment gateway service configuration (Local Working Source)."""

from dataclasses import dataclass
import os


@dataclass
class GatewayConfig:
    environment: str = "production"
    api_base_url: str = "https://api.payments.internal/v1"
    timeout_seconds: int = 15
    max_retries: int = 2
    enable_idempotency: bool = True
    legacy_xml_fallback: bool = True
    log_level: str = "INFO"


def build_headers(api_key: str) -> dict[str, str]:
    # Build standard authentication headers
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Client-Version": "1.4.0",
    }
    return headers


def validate_amount(amount_cents: int, currency: str = "USD") -> bool:
    if amount_cents <= 0:
        return False
    if currency not in {"USD", "EUR"}:
        return False
    return True


def format_receipt_id(tx_id: str) -> str:
    return f"RCPT-{tx_id.strip().upper()}"
'''

SAMPLE_TARGET_CODE = '''"""Payment gateway service configuration (Incoming Release Target)."""

from dataclasses import dataclass
import os


@dataclass
class GatewayConfig:
    environment: str = "production"
    api_base_url: str = "https://api.payments.internal/v2"
    timeout_seconds: int = 30
    max_retries: int = 4
    enable_idempotency: bool = True
    enable_circuit_breaker: bool = True
    log_level: str = "WARNING"


def build_headers(api_key: str, trace_id: str = "") -> dict[str, str]:
    # Build standard authentication headers
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Client-Version": "2.1.0",
        "X-Trace-ID": trace_id,
    }
    return headers


def validate_amount(amount_cents: int, currency: str = "USD") -> bool:
    if amount_cents <= 0:
        return False
    if currency not in {"USD", "EUR", "GBP", "SGD"}:
        return False
    return True


def format_receipt_id(tx_id: str) -> str:
    return f"RCPT-{tx_id.strip().upper()}"
'''


class RegexFilterDialog(QDialog):
    """Dialog for managing custom regular expression ignore rules."""

    PRESETS: list[tuple[str, str]] = [
        ("ISO Timestamps (YYYY-MM-DD HH:MM:SS)", r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?"),
        ("Python Single-Line Comments (# ...)", r"#.*$"),
        ("C/JS Single-Line Comments (// ...)", r"//.*$"),
        ("UUID v4 Identifiers", r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"),
    ]

    def __init__(
        self,
        patterns: list[str],
        theme: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Regex Ignore Rules")
        self.resize(540, 380)
        self.setProperty("theme", theme)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        desc = QLabel(
            "Substrings matching any active regular expression below are stripped before "
            "comparing Source and Target lines. Original text remains intact when merging."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        input_row = QHBoxLayout()
        self.pattern_input = QLineEdit()
        self.pattern_input.setPlaceholderText(r"Enter regex pattern (e.g. \d{4}-\d{2}-\d{2})...")
        self.add_btn = QPushButton("Add Rule")
        self.add_btn.setObjectName("PrimaryButton")
        self.add_btn.clicked.connect(self._on_add_pattern)
        input_row.addWidget(self.pattern_input, stretch=1)
        input_row.addWidget(self.add_btn)
        layout.addLayout(input_row)

        preset_row = QHBoxLayout()
        preset_lbl = QLabel("Quick Presets:")
        preset_row.addWidget(preset_lbl)
        for label, regex in self.PRESETS:
            btn = QPushButton(label.split(" (")[0])
            btn.setToolTip(f"Add pattern: {regex}")
            btn.clicked.connect(lambda _checked=False, r=regex: self._insert_preset(r))
            preset_row.addWidget(btn)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)

        self.list_widget = QListWidget()
        for pat in patterns:
            self.list_widget.addItem(pat)
        layout.addWidget(self.list_widget, stretch=1)

        bottom_row = QHBoxLayout()
        self.remove_btn = QPushButton("Remove Selected")
        self.remove_btn.clicked.connect(self._on_remove_selected)
        bottom_row.addWidget(self.remove_btn)
        bottom_row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom_row.addWidget(buttons)
        layout.addLayout(bottom_row)

    def _insert_preset(self, regex: str) -> None:
        existing = self.patterns()
        if regex not in existing:
            self.list_widget.addItem(regex)

    def _on_add_pattern(self) -> None:
        pat = self.pattern_input.text().strip()
        is_valid, err = validate_regex(pat)
        if not is_valid:
            QMessageBox.warning(self, "Invalid Regular Expression", f"Cannot compile regex:\n{err}")
            return
        if pat not in self.patterns():
            self.list_widget.addItem(pat)
        self.pattern_input.clear()

    def _on_remove_selected(self) -> None:
        for item in self.list_widget.selectedItems():
            row = self.list_widget.row(item)
            self.list_widget.takeItem(row)

    def patterns(self) -> list[str]:
        return [self.list_widget.item(i).text() for i in range(self.list_widget.count())]


class MainWindow(QMainWindow):
    """Primary PyMerge desktop window coordinating File/Folder UI, DiffEngines, and SQLite Storage."""

    def __init__(
        self,
        storage: StorageManager,
        qss_path: Path,
        initial_source: Path | None = None,
        initial_target: Path | None = None,
        initial_theme: str | None = None,
    ) -> None:
        super().__init__()
        self.storage = storage
        self.qss_path = qss_path
        self.merge_engine = DiffEngine(context_lines=3)

        self.source_path: Path | None = None
        self.target_path: Path | None = None
        self.current_theme: str = initial_theme or str(
            self.storage.get_setting("theme", "dark")
        )
        if self.current_theme not in {"dark", "light"}:
            self.current_theme = "dark"

        saved_filters = FilterConfig.from_dict(self.storage.get_setting("filter_config"))
        self.filter_config = saved_filters

        self.setWindowTitle("PyMerge — 2-Way File & Folder Visual Diff + Controlled Merge")
        self.resize(1460, 900)

        self._build_ui()
        self._setup_shortcuts()
        self._load_stylesheet()
        self.apply_theme(self.current_theme)

        if initial_source and initial_target and initial_source.is_dir() and initial_target.is_dir():
            self._load_demo_workspace()
            self.open_folder_pair(initial_source, initial_target)
        elif initial_source and initial_target:
            self.open_pair(initial_source, initial_target)
        elif initial_source and initial_source.is_dir():
            self._load_demo_workspace()
            self.workspace_tabs.setCurrentIndex(1)
            self.folder_compare.source_folder = initial_source.resolve()
            self.folder_compare.src_folder_edit.setText(str(initial_source.resolve()))
        elif initial_source:
            self.open_source_file(initial_source)
        elif initial_target:
            self.open_target_file(initial_target)
        else:
            self._load_demo_workspace()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("CentralWorkspace")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Modern Top Ribbon / Toolbar Container
        ribbon_container = QWidget(self)
        ribbon_container.setObjectName("RibbonContainer")
        ribbon_layout = QVBoxLayout(ribbon_container)
        ribbon_layout.setContentsMargins(0, 0, 0, 0)
        ribbon_layout.setSpacing(0)

        self.toolbar = QToolBar("Main Actions", self)
        self.toolbar.setMovable(False)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        ribbon_layout.addWidget(self.toolbar)
        root_layout.addWidget(ribbon_container)

        # 2. Workspace Tabs (Tab 0: File Compare | Tab 1: Folder Compare)
        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.currentChanged.connect(self._on_workspace_tab_changed)

        # --- Tab 0: 2-Way File Compare + SQLite Snapshots Dock ---
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.main_splitter.setHandleWidth(3)

        diff_container = QWidget(self)
        diff_vbox = QVBoxLayout(diff_container)
        diff_vbox.setContentsMargins(0, 0, 0, 0)
        diff_vbox.setSpacing(0)

        headers_row = QHBoxLayout()
        headers_row.setContentsMargins(0, 0, 0, 0)
        headers_row.setSpacing(0)

        self.source_header = self._create_pane_header(is_source=True)
        self.target_header = self._create_pane_header(is_source=False)
        headers_row.addWidget(self.source_header, stretch=1)
        headers_row.addWidget(self.target_header, stretch=1)
        diff_vbox.addLayout(headers_row)

        self.diff_editor = DiffEditorWidget(self)
        self.diff_editor.set_filter_config(self.filter_config)
        self.diff_editor.diff_updated.connect(self._on_diff_updated)
        self.diff_editor.source_modified.connect(self._on_source_dirty_changed)
        self.diff_editor.merge_hunk_requested.connect(self.merge_hunk)
        self.diff_editor.merge_row_requested.connect(self.merge_single_row)
        self.diff_editor.active_hunk_changed.connect(self._on_active_hunk_changed)
        diff_vbox.addWidget(self.diff_editor, stretch=1)

        self.main_splitter.addWidget(diff_container)

        self.snapshot_dock = self._create_snapshot_panel()
        self.main_splitter.addWidget(self.snapshot_dock)
        self.main_splitter.setStretchFactor(0, 4)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([1140, 320])

        self.workspace_tabs.addTab(self.main_splitter, "File Compare")

        # --- Tab 1: 2-Way Folder Compare ---
        self.folder_compare = FolderCompareWidget(self)
        self.folder_compare.set_filter_config(self.filter_config)
        self.folder_compare.file_pair_activated.connect(self._on_folder_file_pair_activated)
        self.folder_compare.status_message.connect(self._on_folder_status_message)
        self.workspace_tabs.addTab(self.folder_compare, "Folder Compare")

        root_layout.addWidget(self.workspace_tabs, stretch=1)

        # Populate toolbar AFTER diff_editor, folder_compare, and snapshot_dock exist
        self._populate_toolbar()

        # 3. Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)

        self.status_message_lbl = QLabel("Ready")
        self.stats_lbl = QLabel("+0  -0  ~0  =0")
        self.filter_status_lbl = QLabel("Filters: 1 active")
        self.status_bar.addWidget(self.status_message_lbl, stretch=1)
        self.status_bar.addPermanentWidget(self.filter_status_lbl)
        self.status_bar.addPermanentWidget(self.stats_lbl)

        # Sync initial tab toolbar/status states AFTER all widgets and status labels exist
        self._on_workspace_tab_changed(self.workspace_tabs.currentIndex())

    def _populate_toolbar(self) -> None:
        # File & Folder Actions
        open_src_act = QAction("Open Source...", self)
        open_src_act.setToolTip("Choose editable Source file (Ctrl+O)")
        open_src_act.triggered.connect(lambda: self.open_source_file())
        self.toolbar.addAction(open_src_act)

        open_tgt_act = QAction("Open Target...", self)
        open_tgt_act.setToolTip("Choose read-only Target reference file (Ctrl+Shift+O)")
        open_tgt_act.triggered.connect(lambda: self.open_target_file())
        self.toolbar.addAction(open_tgt_act)

        compare_folders_act = QAction("Compare Folders...", self)
        compare_folders_act.setToolTip("Select Source and Target folders to compare (Ctrl+Shift+F)")
        compare_folders_act.triggered.connect(self.open_folder_comparison)
        self.toolbar.addAction(compare_folders_act)

        self.recent_btn = QToolButton(self)
        self.recent_btn.setText("Recent Pairs ▾")
        self.recent_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.recent_menu = QMenu(self.recent_btn)
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        self.recent_btn.setMenu(self.recent_menu)
        self.toolbar.addWidget(self.recent_btn)

        self.save_src_act = QAction("Save Source", self)
        self.save_src_act.setToolTip("Save merged changes to Source file (Ctrl+S)")
        self.save_src_act.triggered.connect(self.save_source_file)
        self.toolbar.addAction(self.save_src_act)

        save_as_act = QAction("Save As...", self)
        save_as_act.setToolTip("Save Source buffer to a new file (Ctrl+Shift+S)")
        save_as_act.triggered.connect(self.save_source_file_as)
        self.toolbar.addAction(save_as_act)

        reload_act = QAction("Reload", self)
        reload_act.setToolTip("Reload active file or folder comparison from disk (F5)")
        reload_act.triggered.connect(self.reload_active_workspace)
        self.toolbar.addAction(reload_act)

        self.toolbar.addSeparator()

        # Navigation Actions
        self.prev_diff_act = QAction("↑ Prev Diff", self)
        self.prev_diff_act.setToolTip("Jump to previous difference hunk (F7 / Alt+Up)")
        self.prev_diff_act.triggered.connect(self.diff_editor.previous_hunk)
        self.toolbar.addAction(self.prev_diff_act)

        self.next_diff_act = QAction("↓ Next Diff", self)
        self.next_diff_act.setToolTip("Jump to next difference hunk (F8 / Alt+Down)")
        self.next_diff_act.triggered.connect(self.diff_editor.next_hunk)
        self.toolbar.addAction(self.next_diff_act)

        self.hunk_counter_lbl = QLabel("Hunk 0 / 0")
        self.hunk_counter_lbl.setObjectName("HunkCounterPill")
        self.toolbar.addWidget(self.hunk_counter_lbl)

        self.toolbar.addSeparator()

        # Controlled One-Way Merge Actions (Target -> Source)
        self.merge_current_act = QAction("⇐ Merge Hunk", self)
        self.merge_current_act.setToolTip(
            "Copy active hunk from Read-Only Target into Editable Source (Alt+Left)"
        )
        self.merge_current_act.triggered.connect(self.merge_active_hunk)
        self.toolbar.addAction(self.merge_current_act)

        self.merge_all_act = QAction("⇇ Merge All", self)
        self.merge_all_act.setToolTip(
            "Merge all hunks from Target into Source after creating a SQLite backup snapshot"
        )
        self.merge_all_act.triggered.connect(self.merge_all_hunks)
        self.toolbar.addAction(self.merge_all_act)

        self.toolbar.addSeparator()

        # Comparison Filters & Folding
        self.fold_act = QAction("Fold Context", self)
        self.fold_act.setCheckable(True)
        self.fold_act.setChecked(True)
        self.fold_act.setToolTip("Collapse unchanged context lines between diff hunks (Ctrl+K)")
        self.fold_act.toggled.connect(self.diff_editor.set_folding_enabled)
        self.toolbar.addAction(self.fold_act)

        self.ignore_ws_act = QAction("Ignore Whitespace", self)
        self.ignore_ws_act.setCheckable(True)
        self.ignore_ws_act.setChecked(self.filter_config.ignore_whitespace)
        self.ignore_ws_act.toggled.connect(self._on_filter_toggled)
        self.toolbar.addAction(self.ignore_ws_act)

        self.ignore_eol_act = QAction("Ignore EOL", self)
        self.ignore_eol_act.setCheckable(True)
        self.ignore_eol_act.setChecked(self.filter_config.ignore_eol)
        self.ignore_eol_act.setToolTip("Ignore CRLF vs LF line-ending differences")
        self.ignore_eol_act.toggled.connect(self._on_filter_toggled)
        self.toolbar.addAction(self.ignore_eol_act)

        self.ignore_case_act = QAction("Ignore Case", self)
        self.ignore_case_act.setCheckable(True)
        self.ignore_case_act.setChecked(self.filter_config.ignore_case)
        self.ignore_case_act.toggled.connect(self._on_filter_toggled)
        self.toolbar.addAction(self.ignore_case_act)

        self.regex_btn_act = QAction("Regex Rules...", self)
        self.regex_btn_act.setToolTip("Configure regex patterns ignored during comparison")
        self.regex_btn_act.triggered.connect(self._open_regex_dialog)
        self.toolbar.addAction(self.regex_btn_act)

        self.toolbar.addSeparator()

        # Snapshots Drawer & Theme Toggle
        self.snapshots_toggle_act = QAction("Snapshots", self)
        self.snapshots_toggle_act.setCheckable(True)
        self.snapshots_toggle_act.setChecked(True)
        self.snapshots_toggle_act.setToolTip("Show/hide SQLite Snapshots & Rollback drawer (Ctrl+H)")
        self.snapshots_toggle_act.toggled.connect(self.snapshot_dock.setVisible)
        self.toolbar.addAction(self.snapshots_toggle_act)

        self.theme_toggle_act = QAction("Light Mode", self)
        self.theme_toggle_act.setToolTip("Switch between Dark Mode and Light Mode (Ctrl+T)")
        self.theme_toggle_act.triggered.connect(self.toggle_theme)
        self.toolbar.addAction(self.theme_toggle_act)

    def _create_pane_header(self, is_source: bool) -> QWidget:
        header = QWidget(self)
        header.setObjectName("PaneHeaderBar")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        badge = QLabel("EDITABLE SOURCE" if is_source else "READ-ONLY TARGET")
        badge.setObjectName("SourceRoleBadge" if is_source else "TargetRoleBadge")
        layout.addWidget(badge)

        path_edit = QLineEdit()
        path_edit.setReadOnly(True)
        path_edit.setPlaceholderText(
            "Select Source file..." if is_source else "Select Target reference file..."
        )
        layout.addWidget(path_edit, stretch=1)

        eol_pill = QLabel("LF")
        eol_pill.setObjectName("MetaPill")
        layout.addWidget(eol_pill)

        browse_btn = QPushButton("Browse")
        if is_source:
            self.source_path_edit = path_edit
            self.source_eol_pill = eol_pill
            self.source_dirty_dot = QLabel("")
            layout.insertWidget(1, self.source_dirty_dot)
            browse_btn.clicked.connect(lambda: self.open_source_file())
        else:
            self.target_path_edit = path_edit
            self.target_eol_pill = eol_pill
            browse_btn.clicked.connect(lambda: self.open_target_file())

        layout.addWidget(browse_btn)
        return header

    def _create_snapshot_panel(self) -> QWidget:
        panel = QWidget(self)
        panel.setObjectName("SnapshotDock")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel("Session Snapshots & Rollback")
        title.setStyleSheet("font-weight: 700; font-size: 13px;")
        title_row.addWidget(title)
        title_row.addStretch(1)

        checkpoint_btn = QPushButton("+ Checkpoint")
        checkpoint_btn.setToolTip("Save a manual SQLite rollback checkpoint of the current Source")
        checkpoint_btn.clicked.connect(self.create_manual_checkpoint)
        title_row.addWidget(checkpoint_btn)
        layout.addLayout(title_row)

        subtitle = QLabel(
            "Automatic pre-merge snapshots are stored in SQLite. Select any checkpoint below to restore."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("font-size: 11px; opacity: 0.85;")
        layout.addWidget(subtitle)

        self.snapshot_list = QListWidget()
        self.snapshot_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.snapshot_list.itemDoubleClicked.connect(lambda _item: self.restore_selected_snapshot())
        layout.addWidget(self.snapshot_list, stretch=1)

        btn_row = QHBoxLayout()
        self.restore_btn = QPushButton("Restore Selected")
        self.restore_btn.setObjectName("PrimaryButton")
        self.restore_btn.clicked.connect(self.restore_selected_snapshot)
        btn_row.addWidget(self.restore_btn, stretch=1)

        self.delete_snap_btn = QPushButton("Delete")
        self.delete_snap_btn.clicked.connect(self.delete_selected_snapshot)
        btn_row.addWidget(self.delete_snap_btn)
        layout.addLayout(btn_row)

        return panel

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+O"), self, activated=lambda: self.open_source_file())
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, activated=lambda: self.open_target_file())
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, activated=self.open_folder_comparison)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_source_file)
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, activated=self.save_source_file_as)
        QShortcut(QKeySequence("F5"), self, activated=self.reload_active_workspace)
        QShortcut(QKeySequence("F8"), self, activated=self.diff_editor.next_hunk)
        QShortcut(QKeySequence("Alt+Down"), self, activated=self.diff_editor.next_hunk)
        QShortcut(QKeySequence("F7"), self, activated=self.diff_editor.previous_hunk)
        QShortcut(QKeySequence("Alt+Up"), self, activated=self.diff_editor.previous_hunk)
        QShortcut(QKeySequence("Alt+Left"), self, activated=self.merge_active_hunk)
        QShortcut(QKeySequence("Ctrl+Alt+Left"), self, activated=self.merge_all_hunks)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.fold_act.toggle)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.snapshots_toggle_act.toggle)
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self.toggle_theme)

    # ------------------------------------------------------------------
    # Theme & Stylesheet Management
    # ------------------------------------------------------------------

    def _load_stylesheet(self) -> None:
        if self.qss_path.exists():
            qss = self.qss_path.read_text(encoding="utf-8")
            self.setStyleSheet(qss)

    def apply_theme(self, theme_name: str) -> None:
        self.current_theme = theme_name
        self.storage.set_setting("theme", theme_name)
        self.theme_toggle_act.setText("Light Mode" if theme_name == "dark" else "Dark Mode")

        widgets = [self, *self.findChildren(QWidget)]
        for widget in widgets:
            widget.setProperty("theme", theme_name)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

        self.diff_editor.set_theme(theme_name)
        self.folder_compare.set_theme(theme_name)
        self.update()

    def toggle_theme(self) -> None:
        next_theme = "light" if self.current_theme == "dark" else "dark"
        self.apply_theme(next_theme)
        self.status_message_lbl.setText(f"Switched to {next_theme.capitalize()} Mode")

    # ------------------------------------------------------------------
    # Workspace Tabs & Folder Compare Actions
    # ------------------------------------------------------------------

    def _on_workspace_tab_changed(self, index: int) -> None:
        if not hasattr(self, "prev_diff_act") or not hasattr(self, "stats_lbl"):
            return

        is_file_tab = index == 0
        has_hunks = (
            self.diff_editor.diff_result is not None
            and self.diff_editor.diff_result.stats.hunk_count > 0
        )
        self.prev_diff_act.setEnabled(is_file_tab and has_hunks)
        self.next_diff_act.setEnabled(is_file_tab and has_hunks)
        self.merge_current_act.setEnabled(is_file_tab and has_hunks)
        self.merge_all_act.setEnabled(is_file_tab and has_hunks)
        self.fold_act.setEnabled(is_file_tab)

        if not is_file_tab and self.folder_compare.current_result is not None:
            st = self.folder_compare.current_result.stats
            self.stats_lbl.setText(
                f"+{st.only_target_files} target-only   -{st.only_source_files} source-only   "
                f"~{st.modified_files} modified   ={st.identical_files} identical"
            )
        elif is_file_tab and self.diff_editor.diff_result is not None:
            self._on_diff_updated(self.diff_editor.diff_result)

    def open_folder_comparison(self) -> None:
        self.workspace_tabs.setCurrentIndex(1)
        self.folder_compare.choose_both_folders()

    def open_folder_pair(self, source_dir: Path, target_dir: Path) -> None:
        self.workspace_tabs.setCurrentIndex(1)
        self.folder_compare.open_folders(source_dir, target_dir)

    def _on_folder_file_pair_activated(self, source_file: Path, target_file: Path) -> None:
        self.workspace_tabs.setCurrentIndex(0)
        self.open_pair(source_file, target_file)

    def _on_folder_status_message(self, msg: str) -> None:
        self.status_message_lbl.setText(msg)
        if self.folder_compare.current_result is not None:
            st = self.folder_compare.current_result.stats
            self.stats_lbl.setText(
                f"+{st.only_target_files} target-only   -{st.only_source_files} source-only   "
                f"~{st.modified_files} modified   ={st.identical_files} identical"
            )

    # ------------------------------------------------------------------
    # File Loading, Saving & Session Management
    # ------------------------------------------------------------------

    def _current_session_key(self) -> str:
        return self.storage.build_session_key(
            str(self.source_path) if self.source_path else None,
            str(self.target_path) if self.target_path else None,
        )

    def _load_demo_workspace(self) -> None:
        self.source_path = None
        self.target_path = None
        self.source_path_edit.setText("Sample: config_local.py (In-Memory Buffer)")
        self.target_path_edit.setText("Sample: config_release.py (Read-Only Reference)")

        result = self.diff_editor.load_buffers(
            SAMPLE_SOURCE_CODE,
            SAMPLE_TARGET_CODE,
            mark_dirty=False,
        )
        session_key = self._current_session_key()
        if not self.storage.get_snapshots(session_key, limit=1):
            self.storage.create_snapshot(
                session_key=session_key,
                source_path="sample://config_local.py",
                target_path="sample://config_release.py",
                label="Initial Sample Session",
                snapshot_type="initial",
                source_content=SAMPLE_SOURCE_CODE,
                target_content=SAMPLE_TARGET_CODE,
                hunks_remaining=result.stats.hunk_count,
            )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            "Loaded interactive sample workspace — use 'File Compare' or switch to 'Folder Compare'"
        )

    @staticmethod
    def _read_text_file(path: Path) -> str:
        raw_bytes = path.read_bytes()
        for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                return raw_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace")

    def open_source_file(self, file_path: Path | None = None) -> None:
        if not self._confirm_discard_unsaved():
            return
        if file_path is None:
            chosen, _ = QFileDialog.getOpenFileName(
                self,
                "Open Editable Source File",
                str(self.source_path.parent) if self.source_path else str(Path.home()),
                "All Files (*.*)",
            )
            if not chosen:
                return
            file_path = Path(chosen)

        if not file_path.is_file():
            QMessageBox.warning(self, "File Not Found", f"Source file does not exist:\n{file_path}")
            return

        self.workspace_tabs.setCurrentIndex(0)
        src_text = self._read_text_file(file_path)
        tgt_text = self.diff_editor.get_target_text()
        self.source_path = file_path.resolve()
        self.source_path_edit.setText(str(self.source_path))

        result = self.diff_editor.load_buffers(src_text, tgt_text, mark_dirty=False)
        self._record_session_loaded(result)

    def open_target_file(self, file_path: Path | None = None) -> None:
        if file_path is None:
            chosen, _ = QFileDialog.getOpenFileName(
                self,
                "Open Read-Only Target File",
                str(self.target_path.parent) if self.target_path else str(Path.home()),
                "All Files (*.*)",
            )
            if not chosen:
                return
            file_path = Path(chosen)

        if not file_path.is_file():
            QMessageBox.warning(self, "File Not Found", f"Target file does not exist:\n{file_path}")
            return

        self.workspace_tabs.setCurrentIndex(0)
        tgt_text = self._read_text_file(file_path)
        src_text = self.diff_editor.get_source_text()
        self.target_path = file_path.resolve()
        self.target_path_edit.setText(str(self.target_path))

        result = self.diff_editor.load_buffers(
            src_text,
            tgt_text,
            mark_dirty=self.diff_editor.is_dirty(),
        )
        self._record_session_loaded(result)

    def open_pair(self, source_path: Path, target_path: Path) -> None:
        if not self._confirm_discard_unsaved():
            return
        if not source_path.is_file() or not target_path.is_file():
            QMessageBox.warning(
                self,
                "Missing File",
                f"One or both files could not be found:\nSource: {source_path}\nTarget: {target_path}",
            )
            return

        self.workspace_tabs.setCurrentIndex(0)
        src_text = self._read_text_file(source_path)
        tgt_text = self._read_text_file(target_path)
        self.source_path = source_path.resolve()
        self.target_path = target_path.resolve()
        self.source_path_edit.setText(str(self.source_path))
        self.target_path_edit.setText(str(self.target_path))

        result = self.diff_editor.load_buffers(src_text, tgt_text, mark_dirty=False)
        self._record_session_loaded(result)

    def _record_session_loaded(self, result: DiffResult) -> None:
        session_key = self._current_session_key()
        src_str = str(self.source_path) if self.source_path else ""
        tgt_str = str(self.target_path) if self.target_path else ""

        if self.source_path and self.target_path:
            self.storage.record_comparison(src_str, tgt_str, hunk_count=result.stats.hunk_count)

        self.storage.create_snapshot(
            session_key=session_key,
            source_path=src_str,
            target_path=tgt_str,
            label="Session Loaded",
            snapshot_type="initial",
            source_content=self.diff_editor.get_source_text(),
            target_content=self.diff_editor.get_target_text(),
            hunks_remaining=result.stats.hunk_count,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            f"Loaded comparison ({result.stats.hunk_count} difference hunks detected)"
        )

    def save_source_file(self) -> bool:
        if self.source_path is None:
            return self.save_source_file_as()

        content = self.diff_editor.get_source_text()
        self.source_path.write_bytes(content.encode("utf-8"))
        self.diff_editor.set_dirty(False)

        hunks_left = (
            self.diff_editor.diff_result.stats.hunk_count
            if self.diff_editor.diff_result
            else 0
        )
        self.storage.create_snapshot(
            session_key=self._current_session_key(),
            source_path=str(self.source_path),
            target_path=str(self.target_path) if self.target_path else "",
            label=f"Saved to {self.source_path.name}",
            snapshot_type="post_save",
            source_content=content,
            target_content=self.diff_editor.get_target_text(),
            hunks_remaining=hunks_left,
        )
        self._refresh_snapshot_list()

        # Keep Folder Compare status in sync if an active folder comparison includes this file
        if self.folder_compare.source_folder and self.folder_compare.target_folder:
            self.folder_compare.refresh_comparison()

        self.status_message_lbl.setText(f"Saved Source to {self.source_path}")
        return True

    def save_source_file_as(self) -> bool:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save Merged Source As",
            str(self.source_path) if self.source_path else str(Path.home() / "merged_output.txt"),
            "All Files (*.*)",
        )
        if not chosen:
            return False
        self.source_path = Path(chosen).resolve()
        self.source_path_edit.setText(str(self.source_path))
        return self.save_source_file()

    def reload_active_workspace(self) -> None:
        if self.workspace_tabs.currentIndex() == 1:
            self.folder_compare.refresh_comparison()
            return
        self.reload_files()

    def reload_files(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        if self.source_path and self.target_path:
            self.open_pair(self.source_path, self.target_path)
        elif self.source_path:
            self.open_source_file(self.source_path)
        elif self.target_path:
            self.open_target_file(self.target_path)
        else:
            self._load_demo_workspace()

    def _populate_recent_menu(self) -> None:
        self.recent_menu.clear()
        records = self.storage.get_recent_comparisons(limit=12)
        if not records:
            empty_act = QAction("No recent comparisons", self)
            empty_act.setEnabled(False)
            self.recent_menu.addAction(empty_act)
            return

        for rec in records:
            src_name = Path(rec.source_path).name
            tgt_name = Path(rec.target_path).name
            label = f"{src_name}  ↔  {tgt_name}   ({rec.hunk_count} hunks)"
            act = QAction(label, self)
            act.setToolTip(f"Source: {rec.source_path}\nTarget: {rec.target_path}")
            act.triggered.connect(
                lambda _checked=False, s=Path(rec.source_path), t=Path(rec.target_path): self.open_pair(s, t)
            )
            self.recent_menu.addAction(act)

        self.recent_menu.addSeparator()
        clear_act = QAction("Clear History", self)
        clear_act.triggered.connect(self.storage.clear_history)
        self.recent_menu.addAction(clear_act)

    # ------------------------------------------------------------------
    # Controlled One-Way Merging (Target -> Source)
    # ------------------------------------------------------------------

    def _save_pre_merge_snapshot(self, label: str) -> int:
        hunks_before = (
            self.diff_editor.diff_result.stats.hunk_count
            if self.diff_editor.diff_result
            else 0
        )
        return self.storage.create_snapshot(
            session_key=self._current_session_key(),
            source_path=str(self.source_path) if self.source_path else "",
            target_path=str(self.target_path) if self.target_path else "",
            label=label,
            snapshot_type="pre_merge",
            source_content=self.diff_editor.get_source_text(),
            target_content=self.diff_editor.get_target_text(),
            hunks_remaining=hunks_before,
        )

    def merge_active_hunk(self) -> None:
        if self.diff_editor.active_hunk_id is not None:
            self.merge_hunk(self.diff_editor.active_hunk_id)

    def merge_hunk(self, hunk_id: int) -> None:
        diff_res = self.diff_editor.diff_result
        if diff_res is None or not (0 <= hunk_id < len(diff_res.hunks)):
            return

        hunk = diff_res.hunks[hunk_id]
        snap_id = self._save_pre_merge_snapshot(f"Pre-Merge: Hunk #{hunk_id + 1}")

        src_text = self.diff_editor.get_source_text()
        tgt_text = self.diff_editor.get_target_text()
        merged_src = self.merge_engine.apply_hunk_to_source(src_text, tgt_text, hunk)

        new_res = self.diff_editor.load_buffers(
            merged_src,
            tgt_text,
            mark_dirty=True,
            preserve_scroll=True,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            f"Merged Hunk #{hunk_id + 1} into Source (SQLite Snapshot #{snap_id} saved; {new_res.stats.hunk_count} hunks remaining)"
        )

    def merge_single_row(self, row_index: int) -> None:
        diff_res = self.diff_editor.diff_result
        if diff_res is None or not (0 <= row_index < len(diff_res.rows)):
            return

        row = diff_res.rows[row_index]
        if row.status == "equal":
            return

        line_ref = row.target_line_no or row.source_line_no or (row_index + 1)
        snap_id = self._save_pre_merge_snapshot(f"Pre-Merge: Line {line_ref}")

        src_text = self.diff_editor.get_source_text()
        tgt_text = self.diff_editor.get_target_text()
        merged_src = self.merge_engine.apply_single_row_to_source(src_text, row)

        self.diff_editor.load_buffers(
            merged_src,
            tgt_text,
            mark_dirty=True,
            preserve_scroll=True,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            f"Merged Line {line_ref} into Source (SQLite Snapshot #{snap_id} saved)"
        )

    def merge_all_hunks(self) -> None:
        diff_res = self.diff_editor.diff_result
        if diff_res is None or not diff_res.hunks:
            return

        reply = QMessageBox.question(
            self,
            "Merge All Changes (Target → Source)",
            f"Apply all {len(diff_res.hunks)} difference hunks from Target into Source?\n\n"
            "A full pre-merge rollback snapshot will be saved to SQLite first.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        snap_id = self._save_pre_merge_snapshot(
            f"Pre-Merge: Apply All ({len(diff_res.hunks)} hunks)"
        )
        src_text = self.diff_editor.get_source_text()
        tgt_text = self.diff_editor.get_target_text()
        merged_src = self.merge_engine.apply_all_hunks_to_source(
            src_text,
            tgt_text,
            filter_config=self.filter_config,
        )

        self.diff_editor.load_buffers(
            merged_src,
            tgt_text,
            mark_dirty=True,
            preserve_scroll=True,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            f"Merged all hunks into Source (SQLite Snapshot #{snap_id} saved)"
        )

    # ------------------------------------------------------------------
    # SQLite Snapshots & Rollback Actions
    # ------------------------------------------------------------------

    def _refresh_snapshot_list(self) -> None:
        self.snapshot_list.clear()
        snapshots = self.storage.get_snapshots(self._current_session_key(), limit=50)
        for snap in snapshots:
            display = (
                f"#{snap.id} • {snap.label}\n"
                f"   {snap.created_at}  |  {snap.hunks_remaining} hunks"
            )
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, snap.id)
            self.snapshot_list.addItem(item)

    def create_manual_checkpoint(self) -> None:
        label, ok = QInputDialog.getText(
            self,
            "Create Rollback Checkpoint",
            "Checkpoint label:",
            text="Manual Checkpoint",
        )
        if not ok or not label.strip():
            return

        hunks_cnt = (
            self.diff_editor.diff_result.stats.hunk_count
            if self.diff_editor.diff_result
            else 0
        )
        snap_id = self.storage.create_snapshot(
            session_key=self._current_session_key(),
            source_path=str(self.source_path) if self.source_path else "",
            target_path=str(self.target_path) if self.target_path else "",
            label=label.strip(),
            snapshot_type="checkpoint",
            source_content=self.diff_editor.get_source_text(),
            target_content=self.diff_editor.get_target_text(),
            hunks_remaining=hunks_cnt,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(f"Created SQLite Checkpoint #{snap_id}: {label.strip()}")

    def restore_selected_snapshot(self) -> None:
        item = self.snapshot_list.currentItem()
        if item is None:
            return
        snap_id = int(item.data(Qt.ItemDataRole.UserRole))
        record: SnapshotRecord | None = self.storage.get_snapshot_by_id(snap_id)
        if record is None:
            return

        self._save_pre_merge_snapshot(f"Safety Backup before Rollback to #{snap_id}")

        self.diff_editor.load_buffers(
            record.source_content,
            record.target_content,
            mark_dirty=True,
            preserve_scroll=True,
        )
        self._refresh_snapshot_list()
        self.status_message_lbl.setText(
            f"Restored Source buffer to Snapshot #{record.id} ({record.label})"
        )

    def delete_selected_snapshot(self) -> None:
        item = self.snapshot_list.currentItem()
        if item is None:
            return
        snap_id = int(item.data(Qt.ItemDataRole.UserRole))
        self.storage.delete_snapshot(snap_id)
        self._refresh_snapshot_list()

    # ------------------------------------------------------------------
    # Filters & State Signals
    # ------------------------------------------------------------------

    def _on_filter_toggled(self) -> None:
        self.filter_config.ignore_whitespace = self.ignore_ws_act.isChecked()
        self.filter_config.ignore_eol = self.ignore_eol_act.isChecked()
        self.filter_config.ignore_case = self.ignore_case_act.isChecked()
        self.storage.set_setting("filter_config", self.filter_config.to_dict())
        self.diff_editor.set_filter_config(self.filter_config)
        self.folder_compare.set_filter_config(self.filter_config)
        self.filter_status_lbl.setText(
            f"Filters: {self.filter_config.active_rule_count()} active"
        )

    def _open_regex_dialog(self) -> None:
        dlg = RegexFilterDialog(
            patterns=self.filter_config.regex_patterns,
            theme=self.current_theme,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.filter_config.regex_patterns = dlg.patterns()
            self.storage.set_setting("filter_config", self.filter_config.to_dict())
            self.diff_editor.set_filter_config(self.filter_config)
            self.folder_compare.set_filter_config(self.filter_config)
            self.filter_status_lbl.setText(
                f"Filters: {self.filter_config.active_rule_count()} active"
            )

    def _on_diff_updated(self, result: DiffResult) -> None:
        stats = result.stats
        if self.workspace_tabs.currentIndex() == 0:
            self.stats_lbl.setText(
                f"+{stats.added_lines} added   -{stats.deleted_lines} removed   "
                f"~{stats.modified_lines} modified   ={stats.unchanged_lines} unchanged"
            )
        self.source_eol_pill.setText(result.source_eol)
        self.target_eol_pill.setText(result.target_eol)
        self.filter_status_lbl.setText(
            f"Filters: {self.filter_config.active_rule_count()} active"
        )

        is_file_tab = self.workspace_tabs.currentIndex() == 0
        has_hunks = stats.hunk_count > 0
        self.prev_diff_act.setEnabled(is_file_tab and has_hunks)
        self.next_diff_act.setEnabled(is_file_tab and has_hunks)
        self.merge_current_act.setEnabled(is_file_tab and has_hunks)
        self.merge_all_act.setEnabled(is_file_tab and has_hunks)

    def _on_active_hunk_changed(self, current_1_based: int, total: int) -> None:
        self.hunk_counter_lbl.setText(f"Hunk {current_1_based} / {total}")

    def _on_source_dirty_changed(self, dirty: bool) -> None:
        self.source_dirty_dot.setText("●" if dirty else "")
        self.source_dirty_dot.setStyleSheet("color: #F59E0B; font-weight: bold;" if dirty else "")
        title_suffix = " *" if dirty else ""
        src_label = self.source_path.name if self.source_path else "Sample Workspace"
        self.setWindowTitle(f"PyMerge — {src_label}{title_suffix}")

    def _confirm_discard_unsaved(self) -> bool:
        if not self.diff_editor.is_dirty():
            return True
        reply = QMessageBox.question(
            self,
            "Unsaved Source Changes",
            "The Source buffer has unsaved modifications. Save before continuing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Save:
            return self.save_source_file()
        return reply == QMessageBox.StandardButton.Discard

    def closeEvent(self, event: object) -> None:
        if self._confirm_discard_unsaved():
            event.accept()  # type: ignore[attr-defined]
        else:
            event.ignore()  # type: ignore[attr-defined]