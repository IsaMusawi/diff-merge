"""Ribbon Toolbar modern dengan pengelompokan aksi, navigasi diff, auto-merge, dan folding."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class RibbonGroup(QFrame):
    """Satu kelompok tombol aksi berlabel di dalam tab Ribbon."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RibbonGroup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 3)
        outer.setSpacing(3)

        self.buttons_layout = QHBoxLayout()
        self.buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.buttons_layout.setSpacing(4)
        outer.addLayout(self.buttons_layout)

        caption = QLabel(title)
        caption.setObjectName("RibbonGroupCaption")
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(caption)

    def add_button(
        self,
        text: str,
        tooltip: str,
        callback: object,
        *,
        checkable: bool = False,
        checked: bool = False,
        primary: bool = False,
    ) -> QToolButton:
        btn = QToolButton(self)
        btn.setText(text)
        btn.setToolTip(tooltip)
        btn.setCheckable(checkable)
        if checkable:
            btn.setChecked(checked)
        if primary:
            btn.setObjectName("RibbonPrimaryButton")
        else:
            btn.setObjectName("RibbonButton")
        btn.setMinimumHeight(40)
        btn.setMinimumWidth(68)
        btn.clicked.connect(callback)  # type: ignore[arg-type]
        self.buttons_layout.addWidget(btn)
        return btn


class RibbonBar(QWidget):
    """Toolbar bergaya Ribbon modern dengan pintasan keyboard global."""

    newTwoWayRequested = pyqtSignal()
    newThreeWayRequested = pyqtSignal()
    newFolderCompareRequested = pyqtSignal()
    newMediaCompareRequested = pyqtSignal()
    saveLeftRequested = pyqtSignal()
    saveCenterRequested = pyqtSignal()
    saveRightRequested = pyqtSignal()
    refreshRequested = pyqtSignal()

    prevChangeRequested = pyqtSignal()
    nextChangeRequested = pyqtSignal()
    collapseBlockRequested = pyqtSignal()
    expandBlockRequested = pyqtSignal()
    collapseAllUnchangedRequested = pyqtSignal()
    expandAllRequested = pyqtSignal()

    autoMergeRequested = pyqtSignal()
    copyLeftToRightRequested = pyqtSignal()
    copyRightToLeftRequested = pyqtSignal()
    addSyncLinkRequested = pyqtSignal()
    clearSyncLinksRequested = pyqtSignal()
    syncFolderToSourceRequested = pyqtSignal()

    ignoreWhitespaceToggled = pyqtSignal(bool)
    ignoreBlankLinesToggled = pyqtSignal(bool)
    ignoreCaseToggled = pyqtSignal(bool)
    regexFiltersRequested = pyqtSignal()

    exportHtmlRequested = pyqtSignal()
    exportSlideshowRequested = pyqtSignal()
    exportXmlRequested = pyqtSignal()
    exportUnixDiffRequested = pyqtSignal()

    scmCompareRequested = pyqtSignal()
    queueManagerRequested = pyqtSignal()
    registerExplorerRequested = pyqtSignal()
    configureGitRequested = pyqtSignal()
    toggleSplitFolderViewToggled = pyqtSignal(bool)
    toggleThemeRequested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RibbonContainer")
        self.setMaximumHeight(112)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("RibbonTabs")
        layout.addWidget(self.tabs)

        self._build_home_tab()
        self._build_merge_tab()
        self._build_filters_reports_tab()
        self._build_integrations_tab()
        self._bind_shortcuts()

    def _create_tab_page(self, title: str) -> QHBoxLayout:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(6)
        self.tabs.addTab(page, title)
        return row

    def _build_home_tab(self) -> None:
        row = self._create_tab_page("Home & Compare")

        grp_new = RibbonGroup("New Session")
        grp_new.add_button("2-Way\nFile", "Bandingkan dua file teks/dokumen (Ctrl+N)", self.newTwoWayRequested.emit)
        grp_new.add_button("3-Way\nMerge", "Bandingkan & gabungkan tiga file dengan Common Ancestor", self.newThreeWayRequested.emit)
        grp_new.add_button("Folder\nCompare", "Bandingkan dua folder atau arsip .zip/.tar", self.newFolderCompareRequested.emit)
        grp_new.add_button("Image /\nBinary", "Perbandingan piksel gambar atau hex dump biner", self.newMediaCompareRequested.emit)
        row.addWidget(grp_new)

        grp_file = RibbonGroup("File & Refresh")
        grp_file.add_button("Save\nLeft", "Simpan perubahan panel kiri (Ctrl+S)", self.saveLeftRequested.emit)
        grp_file.add_button("Save\nAncestor", "Simpan hasil merge panel tengah (3-Way)", self.saveCenterRequested.emit)
        grp_file.add_button("Save\nRight", "Simpan perubahan panel kanan", self.saveRightRequested.emit)
        grp_file.add_button("Recompare\n(F5)", "Hitung ulang diff saat ini (F5)", self.refreshRequested.emit)
        row.addWidget(grp_file)

        grp_nav = RibbonGroup("Navigate Changes")
        grp_nav.add_button(
            "Previous\nChange",
            "Previous change in comparison (Ctrl+Alt+Up / Ctrl+PageUp)",
            self.prevChangeRequested.emit,
            primary=True,
        )
        grp_nav.add_button(
            "Next\nChange",
            "Next change in comparison (Ctrl+Alt+Down / Ctrl+PageDown)",
            self.nextChangeRequested.emit,
            primary=True,
        )
        row.addWidget(grp_nav)

        grp_fold = RibbonGroup("Collapse / Expand")
        grp_fold.add_button("Collapse\nBlock", "Lipat blok pada posisi kursor saat ini", self.collapseBlockRequested.emit)
        grp_fold.add_button("Expand\nBlock", "Bentangkan blok pada posisi kursor saat ini", self.expandBlockRequested.emit)
        grp_fold.add_button("Collapse\nUnchanged", "Lipat seluruh blok yang tidak berubah", self.collapseAllUnchangedRequested.emit)
        grp_fold.add_button("Expand\nAll", "Bentangkan seluruh blok terlipat", self.expandAllRequested.emit)
        row.addWidget(grp_fold)

        row.addStretch(1)

    def _build_merge_tab(self) -> None:
        row = self._create_tab_page("Merge & Sync")

        grp_auto = RibbonGroup("Three-Way Auto-Merge")
        grp_auto.add_button(
            "Automatic Merge to\nCommon Ancestor",
            "Gabungkan seluruh perubahan non-konflik dari Kiri & Kanan ke panel tengah",
            self.autoMergeRequested.emit,
            primary=True,
        )
        row.addWidget(grp_auto)

        grp_copy = RibbonGroup("Copy Hunk")
        grp_copy.add_button("Copy\nLeft → Right", "Salin blok aktif dari kiri ke kanan", self.copyLeftToRightRequested.emit)
        grp_copy.add_button("Copy\nRight → Left", "Salin blok aktif dari kanan ke kiri", self.copyRightToLeftRequested.emit)
        row.addWidget(grp_copy)

        grp_links = RibbonGroup("Synchronization Links")
        grp_links.add_button(
            "Add Sync\nAnchor",
            "Paksa penyelarasan baris kursor kiri & kanan secara manual",
            self.addSyncLinkRequested.emit,
        )
        grp_links.add_button(
            "Clear All\nAnchors",
            "Hapus seluruh titik jangkar manual",
            self.clearSyncLinksRequested.emit,
        )
        row.addWidget(grp_links)

        grp_folder = RibbonGroup("Folder Sync (Source Only)")
        grp_folder.add_button(
            "Sync Target →\nSource",
            "Sinkronisasi satu arah ketat: hanya memodifikasi panel Source (Target Read-Only)",
            self.syncFolderToSourceRequested.emit,
            primary=True,
        )
        self.btn_split_folder = grp_folder.add_button(
            "Split File\nDiff View",
            "Tampilkan isi diff file langsung di bawah daftar folder",
            self.toggleSplitFolderViewToggled.emit,
            checkable=True,
            checked=True,
        )
        row.addWidget(grp_folder)

        row.addStretch(1)

    def _build_filters_reports_tab(self) -> None:
        row = self._create_tab_page("Filters & Reports")

        grp_filters = RibbonGroup("Comparison Filters")
        self.btn_ignore_ws = grp_filters.add_button(
            "Ignore\nWhitespace",
            "Abaikan perbedaan spasi dan tab",
            self.ignoreWhitespaceToggled.emit,
            checkable=True,
        )
        self.btn_ignore_blank = grp_filters.add_button(
            "Ignore\nBlank Lines",
            "Abaikan baris kosong",
            self.ignoreBlankLinesToggled.emit,
            checkable=True,
        )
        self.btn_ignore_case = grp_filters.add_button(
            "Ignore\nCase",
            "Abaikan perbedaan huruf besar/kecil",
            self.ignoreCaseToggled.emit,
            checkable=True,
        )
        grp_filters.add_button(
            "Regex\nPresets...",
            "Kelola aturan filter pola Regular Expressions (SQLite)",
            self.regexFiltersRequested.emit,
        )
        row.addWidget(grp_filters)

        grp_reports = RibbonGroup("Export Standalone Reports")
        grp_reports.add_button("Export\nHTML", "Ekspor laporan HTML berdampingan mandiri", self.exportHtmlRequested.emit)
        grp_reports.add_button(
            "HTML\nSlideshow",
            "Ekspor presentasi HTML Slideshow interaktif per blok perubahan",
            self.exportSlideshowRequested.emit,
        )
        grp_reports.add_button("Export\nXML", "Ekspor laporan terstruktur XML", self.exportXmlRequested.emit)
        grp_reports.add_button("UNIX\nDiff", "Ekspor patch standar UNIX unified diff", self.exportUnixDiffRequested.emit)
        row.addWidget(grp_reports)

        row.addStretch(1)

    def _build_integrations_tab(self) -> None:
        row = self._create_tab_page("Integrations & Appearance")

        grp_scm = RibbonGroup("Version Control (SCM)")
        grp_scm.add_button(
            "Compare SCM\nRevision...",
            "Bandingkan file lokal dengan revisi Git / SVN / Perforce / Mercurial / TFS",
            self.scmCompareRequested.emit,
        )
        grp_scm.add_button(
            "Configure\nGit Tool",
            "Daftarkan PyMerge Studio sebagai git difftool & mergetool global",
            self.configureGitRequested.emit,
        )
        row.addWidget(grp_scm)

        grp_win = RibbonGroup("Windows 11 & Queue")
        grp_win.add_button(
            "Comparison\nQueue",
            "Lihat & bandingkan item dalam antrean 'Queue for Comparison'",
            self.queueManagerRequested.emit,
        )
        grp_win.add_button(
            "Register Win11\nContext Menu",
            "Pasang menu klik kanan Windows 11 Explorer (HKCU tanpa Admin)",
            self.registerExplorerRequested.emit,
        )
        row.addWidget(grp_win)

        grp_theme = RibbonGroup("Theme")
        grp_theme.add_button(
            "Switch Dark /\nLight Theme",
            "Beralih antara tema antarmuka Dark dan Light",
            self.toggleThemeRequested.emit,
        )
        row.addWidget(grp_theme)

        row.addStretch(1)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Alt+Down"), self, activated=self.nextChangeRequested.emit)
        QShortcut(QKeySequence("Ctrl+PgDown"), self, activated=self.nextChangeRequested.emit)
        QShortcut(QKeySequence("Ctrl+Alt+Up"), self, activated=self.prevChangeRequested.emit)
        QShortcut(QKeySequence("Ctrl+PgUp"), self, activated=self.prevChangeRequested.emit)
        QShortcut(QKeySequence("F5"), self, activated=self.refreshRequested.emit)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.saveLeftRequested.emit)