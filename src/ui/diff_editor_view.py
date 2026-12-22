"""Panel editor diff/merge 2-panel & 3-panel dengan penyelarasan baris horizontal (void filler rows)."""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QTextBlockUserData,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.core.diff_engine import (
    DiffEngine,
    DiffHunk,
    DiffOpType,
    InlineSpan,
    MergeConflictStatus,
    ThreeWayDiffResult,
    ThreeWayHunk,
    TwoWayDiffResult,
)
from src.core.filters import FilterConfig, LinePreProcessor
from src.core.sync_links import SyncLink, SyncLinkManager
from src.ui.linking_canvas import HunkVisualConnection, LinkingCanvas
from src.ui.overview_strip import OverviewStrip


@dataclass(slots=True)
class AlignedLineSpec:
    """Spesifikasi satu baris visual terproyeksi pada panel editor."""

    text: str
    real_line_index: int | None  # None jika baris pengisi (void/phantom alignment row)
    is_phantom: bool
    hunk_id: int
    category: str | None = None  # 'delete', 'insert', 'replace', 'conflict', 'void', atau None
    inline_spans: list[InlineSpan] = field(default_factory=list)
    is_anchor: bool = False
    is_conflict: bool = False


class AlignedBlockUserData(QTextBlockUserData):
    """Metadata per-QTextBlock untuk membedakan baris nyata vs baris pengisi penyelarasan."""

    def __init__(
        self,
        *,
        is_phantom: bool,
        real_line_index: int | None,
        hunk_id: int,
        category: str | None,
        inline_spans: list[InlineSpan],
        is_anchor: bool = False,
        is_conflict: bool = False,
    ) -> None:
        super().__init__()
        self.is_phantom = is_phantom
        self.real_line_index = real_line_index
        self.hunk_id = hunk_id
        self.category = category
        self.inline_spans = inline_spans
        self.is_anchor = is_anchor
        self.is_conflict = is_conflict


@dataclass(slots=True)
class FoldRegion:
    """Rentang baris visual yang dapat dilipat/dibentangkan secara serempak antar-panel."""

    hunk_id: int
    visual_start: int
    visual_end: int  # eksklusif
    is_collapsed: bool
    is_unchanged: bool


class LineNumberGutter(QWidget):
    """Margin nomor baris sejajar (baris void tampil kosong tanpa nomor) dengan tombol fold ▾/▸."""

    foldToggled = pyqtSignal(int)         # hunk_id
    lineAnchorClicked = pyqtSignal(int)   # 0-based real line number

    def __init__(self, editor: CodeDiffPane) -> None:
        super().__init__(editor)
        self._editor = editor
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(self._editor.gutter_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor.paint_gutter(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            real_ln, clicked_fold = self._editor.hit_test_gutter(event.position().toPoint())
            if clicked_fold is not None:
                self.foldToggled.emit(clicked_fold)
                event.accept()
                return
            if real_ln is not None:
                self.lineAnchorClicked.emit(real_ln)
                event.accept()
                return
        super().mousePressEvent(event)


class CodeDiffPane(QPlainTextEdit):
    """Editor kode dengan baris terproyeksi sejajar, arsiran void, inline diff, dan debounce."""

    debouncedTextChanged = pyqtSignal()
    viewportGeometryChanged = pyqtSignal()
    foldToggled = pyqtSignal(int)
    lineAnchorClicked = pyqtSignal(int)

    def __init__(self, side_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.side_name = side_name
        self._is_dark: bool = True
        self._suppress_debounce: bool = False
        self._max_real_line_number: int = 1
        self._fold_by_visual_start: dict[int, FoldRegion] = {}

        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont("Consolas", 11)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)

        self._gutter = LineNumberGutter(self)
        self._gutter.foldToggled.connect(self.foldToggled.emit)
        self._gutter.lineAnchorClicked.connect(self.lineAnchorClicked.emit)

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(220)
        self._debounce_timer.timeout.connect(self.debouncedTextChanged.emit)

        self.blockCountChanged.connect(self._update_gutter_margins)
        self.updateRequest.connect(self._on_update_request)
        self.cursorPositionChanged.connect(self._refresh_extra_selections)
        self.textChanged.connect(self._on_text_modified)

        self._update_gutter_margins(0)

    def set_debounce_ms(self, ms: int) -> None:
        self._debounce_timer.setInterval(max(60, ms))

    def set_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        self._refresh_extra_selections()
        self._gutter.update()
        self.viewport().update()

    def set_plain_text_silent(self, text: str) -> None:
        """Mengganti teks polos awal sebelum perhitungan diff sejajar dijalankan."""
        self._suppress_debounce = True
        self._debounce_timer.stop()
        try:
            self.setPlainText(text)
            self._max_real_line_number = max(1, self.blockCount())
            self._update_gutter_margins(0)
        finally:
            self._suppress_debounce = False

    def get_real_text(self) -> str:
        """Mengekstrak teks file nyata dengan membuang baris pengisi (void/phantom) yang kosong."""
        doc = self.document()
        lines: list[str] = []
        block = doc.begin()
        while block.isValid():
            data = block.userData()
            text = block.text()
            if isinstance(data, AlignedBlockUserData) and data.is_phantom and text == "":
                block = block.next()
                continue
            lines.append(text)
            block = block.next()
        return "\n".join(lines)

    def current_real_line(self) -> int:
        """Mengembalikan indeks baris nyata (0-based) pada posisi kursor aktif."""
        block = self.textCursor().block()
        data = block.userData()
        if isinstance(data, AlignedBlockUserData) and data.real_line_index is not None:
            return data.real_line_index

        # Cari baris nyata terdekat di atas posisi kursor jika berada di baris void
        probe = block.previous()
        while probe.isValid():
            p_data = probe.userData()
            if isinstance(p_data, AlignedBlockUserData) and p_data.real_line_index is not None:
                return p_data.real_line_index
            probe = probe.previous()
        return 0

    def _capture_cursor_anchor(self) -> tuple[int, int, int, int, int]:
        """Menyimpan (real_line_or_visual, visual_row, col, v_scroll, h_scroll) sebelum re-render."""
        cursor = self.textCursor()
        block = cursor.block()
        visual_row = block.blockNumber()
        col = cursor.columnNumber()
        data = block.userData()
        real_ln = data.real_line_index if isinstance(data, AlignedBlockUserData) else None
        v_scroll = self.verticalScrollBar().value()
        h_scroll = self.horizontalScrollBar().value()
        return (-1 if real_ln is None else real_ln, visual_row, col, v_scroll, h_scroll)

    def _restore_cursor_anchor(self, anchor: tuple[int, int, int, int, int]) -> None:
        real_ln, prev_visual, col, v_scroll, h_scroll = anchor
        doc = self.document()
        target_block = doc.end()

        if real_ln >= 0:
            blk = doc.begin()
            while blk.isValid():
                d = blk.userData()
                if isinstance(d, AlignedBlockUserData) and d.real_line_index == real_ln:
                    target_block = blk
                    break
                blk = blk.next()

        if not target_block.isValid():
            target_block = doc.findBlockByNumber(max(0, min(doc.blockCount() - 1, prev_visual)))

        if target_block.isValid():
            new_cursor = QTextCursor(target_block)
            max_col = max(0, target_block.length() - 1)
            new_cursor.setPosition(target_block.position() + min(col, max_col))
            self.setTextCursor(new_cursor)

        self.verticalScrollBar().setValue(v_scroll)
        self.horizontalScrollBar().setValue(h_scroll)

    def apply_aligned_projection(
        self,
        specs: list[AlignedLineSpec],
        fold_regions: list[FoldRegion],
    ) -> None:
        """Menerapkan daftar baris visual sejajar, metadata block, dan status lipatan (collapse/expand)."""
        anchor = self._capture_cursor_anchor()
        self._suppress_debounce = True
        self._debounce_timer.stop()

        try:
            self._fold_by_visual_start = {reg.visual_start: reg for reg in fold_regions}
            max_real = 1
            for sp in specs:
                if sp.real_line_index is not None:
                    max_real = max(max_real, sp.real_line_index + 1)
            self._max_real_line_number = max_real

            joined_text = "\n".join(sp.text for sp in specs)
            if self.toPlainText() != joined_text:
                self.setPlainText(joined_text)

            hidden_visual_rows: set[int] = set()
            for reg in fold_regions:
                if reg.is_collapsed and (reg.visual_end - reg.visual_start) > 1:
                    for v_row in range(reg.visual_start + 1, reg.visual_end):
                        hidden_visual_rows.add(v_row)

            doc = self.document()
            block = doc.begin()
            idx = 0
            any_vis_changed = False

            while block.isValid():
                if idx < len(specs):
                    sp = specs[idx]
                    block.setUserData(
                        AlignedBlockUserData(
                            is_phantom=sp.is_phantom,
                            real_line_index=sp.real_line_index,
                            hunk_id=sp.hunk_id,
                            category=sp.category,
                            inline_spans=sp.inline_spans,
                            is_anchor=sp.is_anchor,
                            is_conflict=sp.is_conflict,
                        )
                    )
                should_visible = idx not in hidden_visual_rows
                if block.isVisible() != should_visible:
                    block.setVisible(should_visible)
                    any_vis_changed = True
                block = block.next()
                idx += 1

            if any_vis_changed:
                doc.markContentsDirty(0, max(1, doc.characterCount()))

            self._update_gutter_margins(0)
            self._restore_cursor_anchor(anchor)
        finally:
            self._suppress_debounce = False

        self._refresh_extra_selections()
        self._gutter.update()
        self.viewport().update()
        self.viewportGeometryChanged.emit()

    def _on_text_modified(self) -> None:
        if not self._suppress_debounce:
            self._debounce_timer.start()

    def gutter_width(self) -> int:
        digits = max(3, len(str(max(1, self._max_real_line_number))))
        return 32 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_gutter_margins(self, _: int) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _on_update_request(self, rect: QRect, dy: int) -> None:
        if dy != 0:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_margins(0)
        self.viewportGeometryChanged.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))
        self.viewportGeometryChanged.emit()

    def _line_bg_color(self, category: str) -> QColor:
        if self._is_dark:
            if category == "delete":
                return QColor(244, 63, 94, 52)    # Merah / Merah Muda (Removed)
            if category == "insert":
                return QColor(16, 185, 129, 50)   # Hijau (Inserted)
            if category == "conflict":
                return QColor(239, 68, 68, 76)    # Merah peringatan konflik
            if category == "void":
                return QColor(148, 163, 184, 18)  # Latar netral untuk baris void alignment
            return QColor(99, 102, 241, 52)       # Biru / Ungu (Changed)
        else:
            if category == "delete":
                return QColor(254, 205, 211, 195)
            if category == "insert":
                return QColor(167, 243, 208, 190)
            if category == "conflict":
                return QColor(254, 178, 178, 215)
            if category == "void":
                return QColor(226, 232, 240, 145)
            return QColor(199, 210, 254, 195)

    def _inline_char_color(self, op: DiffOpType) -> QColor:
        if self._is_dark:
            if op == DiffOpType.DELETE:
                return QColor(244, 63, 94, 140)
            if op == DiffOpType.INSERT:
                return QColor(16, 185, 129, 140)
            return QColor(79, 70, 229, 155)
        else:
            if op == DiffOpType.DELETE:
                return QColor(244, 63, 94, 120)
            if op == DiffOpType.INSERT:
                return QColor(16, 185, 129, 120)
            return QColor(99, 102, 241, 125)

    def _refresh_extra_selections(self) -> None:
        selections: list[QTextEdit.ExtraSelection] = []
        doc = self.document()

        # 1. Sorotan baris kursor aktif
        if not self.isReadOnly():
            cur_sel = QTextEdit.ExtraSelection()
            cur_sel.format.setBackground(QColor(255, 255, 255, 14) if self._is_dark else QColor(15, 23, 42, 14))
            cur_sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            cur_sel.cursor = self.textCursor()
            cur_sel.cursor.clearSelection()
            selections.append(cur_sel)

        # 2. Iterasi per QTextBlock untuk pewarnaan blok & karakter spesifik (in-line diff)
        block = doc.begin()
        while block.isValid():
            if block.isVisible():
                data = block.userData()
                if isinstance(data, AlignedBlockUserData):
                    if data.category is not None:
                        sel = QTextEdit.ExtraSelection()
                        sel.format.setBackground(self._line_bg_color(data.category))
                        sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                        cursor = QTextCursor(block)
                        cursor.clearSelection()
                        sel.cursor = cursor
                        selections.append(sel)

                    if data.inline_spans:
                        block_pos = block.position()
                        block_len = max(0, block.length() - 1)
                        for span in data.inline_spans:
                            s = max(0, min(block_len, span.start))
                            e = max(s, min(block_len, span.end))
                            if e <= s:
                                continue
                            char_sel = QTextEdit.ExtraSelection()
                            char_fmt = QTextCharFormat()
                            char_fmt.setBackground(self._inline_char_color(span.op))
                            char_sel.format = char_fmt
                            c = QTextCursor(doc)
                            c.setPosition(block_pos + s)
                            c.setPosition(block_pos + e, QTextCursor.MoveMode.KeepAnchor)
                            char_sel.cursor = c
                            selections.append(char_sel)
            block = block.next()

        self.setExtraSelections(selections)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        # Gambar arsiran diagonal halus pada baris Void Alignment & lencana lipatan (Collapsed)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()
        vp_width = self.viewport().width()

        hatch_color = QColor(148, 163, 184, 34) if self._is_dark else QColor(100, 116, 139, 42)
        hatch_brush = QBrush(hatch_color, Qt.BrushStyle.BDiagPattern)

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                row_h = self.blockBoundingRect(block).height()
                data = block.userData()

                # 1. Arsiran diagonal pada baris pengisi penyelarasan (Void Row)
                if isinstance(data, AlignedBlockUserData) and data.is_phantom and block.text() == "":
                    void_rect = QRect(0, int(top), vp_width, int(row_h))
                    painter.fillRect(void_rect, hatch_brush)

                # 2. Lencana indikator blok terlipat (Collapsed)
                v_ln = block.blockNumber()
                reg = self._fold_by_visual_start.get(v_ln)
                if reg is not None and reg.is_collapsed and (reg.visual_end - reg.visual_start) > 1:
                    hidden_count = (reg.visual_end - reg.visual_start) - 1
                    badge_text = f"  ⋯ [{hidden_count} baris terlipat — klik ▸ untuk membentangkan]  "
                    fm = self.fontMetrics()
                    text_end_x = fm.horizontalAdvance(block.text()) + 24
                    badge_w = fm.horizontalAdvance(badge_text) + 12
                    badge_rect = QRect(
                        int(text_end_x),
                        int(top) + 1,
                        badge_w,
                        int(row_h) - 2,
                    )
                    bg = QColor("#2d3748") if self._is_dark else QColor("#dbeafe")
                    fg = QColor("#93c5fd") if self._is_dark else QColor("#1e40af")
                    painter.setBrush(bg)
                    painter.setPen(QPen(fg, 1))
                    painter.drawRoundedRect(badge_rect, 4, 4)
                    painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

            block = block.next()
            if block.isValid() and block.isVisible():
                top = bottom
                bottom = top + self.blockBoundingRect(block).height()

    def paint_gutter(self, event: QPaintEvent) -> None:
        painter = QPainter(self._gutter)
        bg = QColor("#161b24") if self._is_dark else QColor("#f1f5f9")
        painter.fillRect(event.rect(), bg)

        border_col = QColor("#2a3241") if self._is_dark else QColor("#cbd5e1")
        painter.setPen(QPen(border_col, 1))
        painter.drawLine(self._gutter.width() - 1, event.rect().top(), self._gutter.width() - 1, event.rect().bottom())

        block = self.firstVisibleBlock()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())

        num_color = QColor("#64748b") if self._is_dark else QColor("#475569")
        active_num_color = QColor("#e2e8f0") if self._is_dark else QColor("#0f172a")
        active_visual_ln = self.textCursor().blockNumber()

        hatch_color = QColor(148, 163, 184, 28) if self._is_dark else QColor(100, 116, 139, 34)
        hatch_brush = QBrush(hatch_color, Qt.BrushStyle.BDiagPattern)

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                row_h = int(self.blockBoundingRect(block).height())
                v_ln = block.blockNumber()
                data = block.userData()

                is_phantom = isinstance(data, AlignedBlockUserData) and data.is_phantom and block.text() == ""
                cat = data.category if isinstance(data, AlignedBlockUserData) else None
                real_idx = data.real_line_index if isinstance(data, AlignedBlockUserData) else v_ln

                if cat is not None:
                    painter.fillRect(0, top, self._gutter.width() - 1, row_h, self._line_bg_color(cat))

                if is_phantom:
                    # Baris void alignment: arsir lembut & JANGAN tampilkan nomor baris
                    painter.fillRect(0, top, self._gutter.width() - 1, row_h, hatch_brush)
                elif real_idx is not None:
                    painter.setPen(active_num_color if v_ln == active_visual_ln else num_color)
                    painter.drawText(
                        4,
                        top,
                        self._gutter.width() - 22,
                        row_h,
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                        str(real_idx + 1),
                    )

                if isinstance(data, AlignedBlockUserData):
                    if data.is_anchor:
                        painter.setPen(QColor("#f59e0b"))
                        painter.drawText(3, top, 14, row_h, Qt.AlignmentFlag.AlignCenter, "⚓")
                    elif data.is_conflict:
                        painter.setPen(QColor("#ef4444"))
                        painter.drawText(3, top, 14, row_h, Qt.AlignmentFlag.AlignCenter, "⚠")

                fold_reg = self._fold_by_visual_start.get(v_ln)
                if fold_reg is not None and (fold_reg.visual_end - fold_reg.visual_start) > 1:
                    marker = "▸" if fold_reg.is_collapsed else "▾"
                    painter.setPen(QColor("#93c5fd") if self._is_dark else QColor("#1d4ed8"))
                    painter.drawText(
                        self._gutter.width() - 18,
                        top,
                        16,
                        row_h,
                        Qt.AlignmentFlag.AlignCenter,
                        marker,
                    )

            block = block.next()
            if block.isValid() and block.isVisible():
                top = bottom
                bottom = top + int(self.blockBoundingRect(block).height())

    def hit_test_gutter(self, pos: QPoint) -> tuple[int | None, int | None]:
        """Mengembalikan (real_line_number_0_based, fold_hunk_id_if_clicked)."""
        block = self.firstVisibleBlock()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())

        while block.isValid():
            if block.isVisible():
                if top <= pos.y() <= bottom:
                    v_ln = block.blockNumber()
                    fold_reg = self._fold_by_visual_start.get(v_ln)
                    if fold_reg is not None and pos.x() >= self._gutter.width() - 20:
                        return None, fold_reg.hunk_id
                    data = block.userData()
                    if isinstance(data, AlignedBlockUserData) and data.real_line_index is not None:
                        return data.real_line_index, None
                    return None, None
                top = bottom
                bottom = top + int(self.blockBoundingRect(block).height())
            block = block.next()
        return None, None

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        v_ln = self.cursorForPosition(event.position().toPoint()).blockNumber()
        reg = self._fold_by_visual_start.get(v_ln)
        if reg is not None and reg.is_collapsed:
            self.foldToggled.emit(reg.hunk_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def visual_y_span(self, visual_start: int, visual_end: int) -> tuple[float, float]:
        """Menghitung koordinat vertikal viewport (top_y, bottom_y) untuk rentang baris visual sejajar."""
        doc = self.document()
        total_blocks = max(1, doc.blockCount())
        offset_y = self.contentOffset().y()

        clamped_start = max(0, min(total_blocks - 1, visual_start))
        start_block = doc.findBlockByNumber(clamped_start)
        while start_block.isValid() and not start_block.isVisible():
            start_block = start_block.previous()
        if not start_block.isValid():
            start_block = doc.begin()

        geom_start = self.blockBoundingGeometry(start_block).translated(0.0, offset_y)
        top_y = geom_start.bottom() if visual_start >= total_blocks else geom_start.top()

        if visual_end <= visual_start:
            return top_y, top_y

        clamped_end = max(clamped_start, min(total_blocks - 1, visual_end - 1))
        end_block = doc.findBlockByNumber(clamped_end)
        while end_block.isValid() and not end_block.isVisible() and end_block.blockNumber() > clamped_start:
            end_block = end_block.previous()
        if not end_block.isValid():
            end_block = start_block

        geom_end = self.blockBoundingGeometry(end_block).translated(0.0, offset_y)
        return top_y, geom_end.bottom()

    def scroll_to_visual_line(self, visual_line: int) -> None:
        """Menggulir editor agar baris visual sejajar terlihat di tengah viewport."""
        doc = self.document()
        target_block = doc.findBlockByNumber(max(0, min(doc.blockCount() - 1, visual_line)))
        if target_block.isValid():
            cursor = QTextCursor(target_block)
            self.setTextCursor(cursor)
            self.centerCursor()


class DiffEditorView(QWidget):
    """Tampilan perbandingan & penggabungan berdampingan dengan baris kode sejajar horizontal."""

    statusMessageChanged = pyqtSignal(str)
    statsUpdated = pyqtSignal(dict)

    def __init__(
        self,
        mode: str = "two_way",
        read_only_left: bool = True,
        read_only_right: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.mode = mode  # 'two_way' | 'three_way'
        self._read_only_left = read_only_left
        self._read_only_right = read_only_right
        self._is_dark = True

        self._engine = DiffEngine()
        self._filter_config = FilterConfig()
        self._sync_manager = SyncLinkManager()

        self._two_way_result: TwoWayDiffResult | None = None
        self._three_way_result: ThreeWayDiffResult | None = None
        self._hunk_visual_bounds: dict[int, tuple[int, int]] = {}
        self._hunk_void_flags: dict[int, tuple[bool, bool]] = {}
        self._collapsed_hunks: set[int] = set()
        self._current_change_idx: int = -1
        self._syncing_scroll: bool = False

        self.left_path: str | None = None
        self.center_path: str | None = None
        self.right_path: str | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(6, 4, 22, 4)
        header_row.setSpacing(8)

        left_default = (
            "Left (Source) [READ-ONLY]" if (self.mode == "two_way" and self._read_only_left) else "Left (Source)"
        )
        self.lbl_left_header = QLabel(left_default)
        self.lbl_left_header.setObjectName("PaneHeaderLabel")
        header_row.addWidget(self.lbl_left_header, 1)

        self.lbl_center_header = QLabel("Common Ancestor (Merged Output)")
        self.lbl_center_header.setObjectName("PaneHeaderCenterLabel")
        self.lbl_center_header.setVisible(self.mode == "three_way")
        header_row.addWidget(self.lbl_center_header, 1)

        right_default = (
            "Right (Target) [READ-ONLY]" if (self.mode == "two_way" and self._read_only_right) else "Right (Target)"
        )
        self.lbl_right_header = QLabel(right_default)
        self.lbl_right_header.setObjectName("PaneHeaderLabel")
        header_row.addWidget(self.lbl_right_header, 1)

        root.addLayout(header_row)

        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)

        self.left_editor = CodeDiffPane("left", self)
        self.left_editor.setReadOnly(self._read_only_left if self.mode == "two_way" else False)
        self.left_editor.debouncedTextChanged.connect(self.recompute_diff)
        self.left_editor.viewportGeometryChanged.connect(self._update_visual_links)
        self.left_editor.foldToggled.connect(self.toggle_hunk_fold)
        body_row.addWidget(self.left_editor, 1)

        self.canvas_primary = LinkingCanvas(self)
        self.canvas_primary.copyHunkRequested.connect(self._on_primary_canvas_copy)
        body_row.addWidget(self.canvas_primary)

        self.center_editor = CodeDiffPane("center", self)
        self.center_editor.setVisible(self.mode == "three_way")
        self.center_editor.debouncedTextChanged.connect(self.recompute_diff)
        self.center_editor.viewportGeometryChanged.connect(self._update_visual_links)
        self.center_editor.foldToggled.connect(self.toggle_hunk_fold)
        body_row.addWidget(self.center_editor, 1)

        self.canvas_secondary = LinkingCanvas(self)
        self.canvas_secondary.setVisible(self.mode == "three_way")
        self.canvas_secondary.copyHunkRequested.connect(self._on_secondary_canvas_copy)
        body_row.addWidget(self.canvas_secondary)

        self.right_editor = CodeDiffPane("right", self)
        self.right_editor.setReadOnly(self._read_only_right if self.mode == "two_way" else False)
        self.right_editor.debouncedTextChanged.connect(self.recompute_diff)
        self.right_editor.viewportGeometryChanged.connect(self._update_visual_links)
        self.right_editor.foldToggled.connect(self.toggle_hunk_fold)
        body_row.addWidget(self.right_editor, 1)

        self.overview_strip = OverviewStrip(self)
        self.overview_strip.jumpRequested.connect(self._on_overview_jump)
        body_row.addWidget(self.overview_strip)

        root.addLayout(body_row, 1)

        self._connect_synchronized_scrolling()

    def _connect_synchronized_scrolling(self) -> None:
        panes = [self.left_editor, self.center_editor, self.right_editor]
        for src_pane in panes:
            src_pane.verticalScrollBar().valueChanged.connect(
                lambda val, origin=src_pane: self._sync_vertical_scroll(origin, val)
            )
            src_pane.horizontalScrollBar().valueChanged.connect(
                lambda val, origin=src_pane: self._sync_horizontal_scroll(origin, val)
            )

    def _sync_vertical_scroll(self, origin: CodeDiffPane, value: int) -> None:
        """Mengunci posisi scrollbar vertikal 1-to-1 karena seluruh panel memiliki baris visual sejajar."""
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            for target in (self.left_editor, self.center_editor, self.right_editor):
                if target is origin or not target.isVisible():
                    continue
                target.verticalScrollBar().setValue(value)
            self._update_visual_links()
        finally:
            self._syncing_scroll = False

    def _sync_horizontal_scroll(self, origin: CodeDiffPane, value: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            for target in (self.left_editor, self.center_editor, self.right_editor):
                if target is origin or not target.isVisible():
                    continue
                target.horizontalScrollBar().setValue(value)
        finally:
            self._syncing_scroll = False

    def set_theme(self, is_dark: bool) -> None:
        """Menerapkan tema Dark/Light ke seluruh panel editor, kanvas, dan peta ikhtisar."""
        self._is_dark = is_dark
        self.left_editor.set_theme(is_dark)
        self.center_editor.set_theme(is_dark)
        self.right_editor.set_theme(is_dark)
        self.canvas_primary.set_theme(is_dark)
        self.canvas_secondary.set_theme(is_dark)
        self.overview_strip.set_theme(is_dark)

    def set_filter_config(self, config: FilterConfig) -> None:
        """Memperbarui konfigurasi filter (whitespace, blank lines, case, regex) dan menghitung ulang diff."""
        self._filter_config = config
        self.recompute_diff()

    def load_two_way(
        self,
        left_text: str,
        right_text: str,
        left_label: str = "Left",
        right_label: str = "Right",
        left_path: str | None = None,
        right_path: str | None = None,
        read_only_left: bool | None = None,
        read_only_right: bool | None = None,
    ) -> None:
        """Memuat konten perbandingan Two-Way ke dalam editor dengan baris sejajar."""
        self.mode = "two_way"
        self.left_path = left_path
        self.center_path = None
        self.right_path = right_path
        self._collapsed_hunks.clear()
        self._current_change_idx = -1

        if read_only_left is not None:
            self._read_only_left = read_only_left
        if read_only_right is not None:
            self._read_only_right = read_only_right

        self.left_editor.setReadOnly(self._read_only_left)
        self.right_editor.setReadOnly(self._read_only_right)

        self.lbl_center_header.setVisible(False)
        self.center_editor.setVisible(False)
        self.canvas_secondary.setVisible(False)

        ro_left_suffix = (
            " [READ-ONLY]" if self._read_only_left and "[READ-ONLY]" not in left_label.upper() else ""
        )
        ro_right_suffix = (
            " [READ-ONLY]" if self._read_only_right and "[READ-ONLY]" not in right_label.upper() else ""
        )
        self.lbl_left_header.setText(f"{left_label}{ro_left_suffix}")
        self.lbl_right_header.setText(f"{right_label}{ro_right_suffix}")

        self.left_editor.set_plain_text_silent(left_text)
        self.right_editor.set_plain_text_silent(right_text)
        self.recompute_diff()

    def load_three_way(
        self,
        left_text: str,
        base_text: str,
        right_text: str,
        left_label: str = "Left (Mine)",
        base_label: str = "Common Ancestor (Merged)",
        right_label: str = "Right (Theirs)",
        left_path: str | None = None,
        center_path: str | None = None,
        right_path: str | None = None,
    ) -> None:
        """Memuat konten perbandingan Three-Way dengan Common Ancestor sejajar di panel tengah."""
        self.mode = "three_way"
        self.left_path = left_path
        self.center_path = center_path
        self.right_path = right_path
        self._collapsed_hunks.clear()
        self._current_change_idx = -1

        self.left_editor.setReadOnly(False)
        self.center_editor.setReadOnly(False)
        self.right_editor.setReadOnly(False)

        self.lbl_center_header.setVisible(True)
        self.center_editor.setVisible(True)
        self.canvas_secondary.setVisible(True)

        self.lbl_left_header.setText(left_label)
        self.lbl_center_header.setText(base_label)
        self.lbl_right_header.setText(right_label)

        self.left_editor.set_plain_text_silent(left_text)
        self.center_editor.set_plain_text_silent(base_text)
        self.right_editor.set_plain_text_silent(right_text)
        self.recompute_diff()

    def get_diff_result(self) -> TwoWayDiffResult | ThreeWayDiffResult | None:
        """Mengembalikan objek hasil diff aktif (untuk laporan atau inspeksi)."""
        return self._three_way_result if self.mode == "three_way" else self._two_way_result

    def get_clean_text(self, which: str) -> str:
        """Mengembalikan teks file nyata (tanpa baris void filler) dari panel tertentu."""
        if which == "left":
            return self.left_editor.get_real_text()
        if which == "center":
            return self.center_editor.get_real_text()
        if which == "right":
            return self.right_editor.get_real_text()
        raise ValueError(f"Panel tidak dikenal: {which}")

    def recompute_diff(self) -> None:
        """Menghitung ulang diff dari teks nyata dan memproyeksikan baris sejajar ke seluruh panel."""
        if self.mode == "three_way":
            res3 = self._engine.compute_three_way(
                left_text=self.left_editor.get_real_text(),
                base_text=self.center_editor.get_real_text(),
                right_text=self.right_editor.get_real_text(),
                filter_config=self._filter_config,
            )
            self._three_way_result = res3
            self._two_way_result = None
            self._apply_three_way_aligned_projection(res3)
            self.statsUpdated.emit(res3.stats)
            self.statusMessageChanged.emit(
                f"3-Way Diff — Left: {res3.stats['left_only']} | Right: {res3.stats['right_only']} | "
                f"Conflicts: {res3.stats['conflicts']} | Unchanged: {res3.stats['unchanged']}"
            )
        else:
            res2 = self._engine.compute_two_way(
                left_text=self.left_editor.get_real_text(),
                right_text=self.right_editor.get_real_text(),
                filter_config=self._filter_config,
                sync_links=self._sync_manager,
            )
            self._two_way_result = res2
            self._three_way_result = None
            self._apply_two_way_aligned_projection(res2)
            self.statsUpdated.emit(res2.stats)
            self.statusMessageChanged.emit(
                f"2-Way Diff — Inserted: {res2.stats['inserted']} | Removed: {res2.stats['deleted']} | "
                f"Changed: {res2.stats['changed']} | Unchanged: {res2.stats['unchanged']}"
            )

    def _apply_two_way_aligned_projection(self, result: TwoWayDiffResult) -> None:
        """Memproyeksikan hasil Two-Way ke daftar baris visual dengan panjang identik di Kiri & Kanan."""
        left_specs: list[AlignedLineSpec] = []
        right_specs: list[AlignedLineSpec] = []
        fold_regions: list[FoldRegion] = []
        overview_markers: list[tuple[float, float, str]] = []

        self._hunk_visual_bounds.clear()
        self._hunk_void_flags.clear()

        links = self._sync_manager.get_links()
        l_anchors = {lnk.left_line for lnk in links}
        r_anchors = {lnk.right_line for lnk in links}

        visual_cursor = 0
        for hunk in result.hunks:
            is_collapsed = hunk.hunk_id in self._collapsed_hunks
            hunk.is_collapsed = is_collapsed
            is_equal = hunk.op == DiffOpType.EQUAL

            row_count = max(len(hunk.left_lines), len(hunk.right_lines))
            if row_count == 0:
                continue

            v_start = visual_cursor
            v_end = visual_cursor + row_count
            self._hunk_visual_bounds[hunk.hunk_id] = (v_start, v_end)
            self._hunk_void_flags[hunk.hunk_id] = (
                len(hunk.left_lines) == 0,
                len(hunk.right_lines) == 0,
            )

            fold_regions.append(
                FoldRegion(
                    hunk_id=hunk.hunk_id,
                    visual_start=v_start,
                    visual_end=v_end,
                    is_collapsed=is_collapsed,
                    is_unchanged=is_equal,
                )
            )

            for idx in range(row_count):
                has_l = idx < len(hunk.left_lines)
                has_r = idx < len(hunk.right_lines)

                if has_l:
                    real_l = hunk.left_start + idx
                    l_cat = None if is_equal else ("delete" if hunk.op == DiffOpType.DELETE else "replace")
                    left_specs.append(
                        AlignedLineSpec(
                            text=hunk.left_lines[idx],
                            real_line_index=real_l,
                            is_phantom=False,
                            hunk_id=hunk.hunk_id,
                            category=l_cat,
                            inline_spans=hunk.inline_left.get(idx, []),
                            is_anchor=(real_l in l_anchors),
                        )
                    )
                else:
                    left_specs.append(
                        AlignedLineSpec(
                            text="",
                            real_line_index=None,
                            is_phantom=True,
                            hunk_id=hunk.hunk_id,
                            category="void",
                        )
                    )

                if has_r:
                    real_r = hunk.right_start + idx
                    r_cat = None if is_equal else ("insert" if hunk.op == DiffOpType.INSERT else "replace")
                    right_specs.append(
                        AlignedLineSpec(
                            text=hunk.right_lines[idx],
                            real_line_index=real_r,
                            is_phantom=False,
                            hunk_id=hunk.hunk_id,
                            category=r_cat,
                            inline_spans=hunk.inline_right.get(idx, []),
                            is_anchor=(real_r in r_anchors),
                        )
                    )
                else:
                    right_specs.append(
                        AlignedLineSpec(
                            text="",
                            real_line_index=None,
                            is_phantom=True,
                            hunk_id=hunk.hunk_id,
                            category="void",
                        )
                    )

            visual_cursor = v_end

        total_visual = max(1, visual_cursor)
        for hunk in result.hunks:
            if hunk.op != DiffOpType.EQUAL and hunk.hunk_id in self._hunk_visual_bounds:
                vs, ve = self._hunk_visual_bounds[hunk.hunk_id]
                overview_markers.append((vs / total_visual, ve / total_visual, hunk.op.value))

        self.left_editor.apply_aligned_projection(left_specs, fold_regions)
        self.right_editor.apply_aligned_projection(right_specs, fold_regions)
        self.overview_strip.set_markers(overview_markers)
        self._update_visual_links()

    def _apply_three_way_aligned_projection(self, result: ThreeWayDiffResult) -> None:
        """Memproyeksikan hasil Three-Way sehingga Kiri, Ancestor (Tengah), dan Kanan sejajar horizontal."""
        left_specs: list[AlignedLineSpec] = []
        base_specs: list[AlignedLineSpec] = []
        right_specs: list[AlignedLineSpec] = []
        fold_regions: list[FoldRegion] = []
        overview_markers: list[tuple[float, float, str]] = []

        self._hunk_visual_bounds.clear()
        self._hunk_void_flags.clear()

        visual_cursor = 0
        for hunk in result.hunks:
            is_collapsed = hunk.hunk_id in self._collapsed_hunks
            hunk.is_collapsed = is_collapsed
            is_unchanged = hunk.status == MergeConflictStatus.UNCHANGED

            row_count = max(len(hunk.left_lines), len(hunk.base_lines), len(hunk.right_lines))
            if row_count == 0:
                continue

            v_start = visual_cursor
            v_end = visual_cursor + row_count
            self._hunk_visual_bounds[hunk.hunk_id] = (v_start, v_end)
            self._hunk_void_flags[hunk.hunk_id] = (
                len(hunk.left_lines) == 0,
                len(hunk.right_lines) == 0,
            )

            fold_regions.append(
                FoldRegion(
                    hunk_id=hunk.hunk_id,
                    visual_start=v_start,
                    visual_end=v_end,
                    is_collapsed=is_collapsed,
                    is_unchanged=is_unchanged,
                )
            )

            is_conflict = hunk.status == MergeConflictStatus.CONFLICT
            if is_unchanged:
                l_cat_base = b_cat_base = r_cat_base = None
            elif is_conflict:
                l_cat_base = b_cat_base = r_cat_base = "conflict"
            elif hunk.status == MergeConflictStatus.LEFT_ONLY:
                l_cat_base, b_cat_base, r_cat_base = "delete", "replace", None
            elif hunk.status == MergeConflictStatus.RIGHT_ONLY:
                l_cat_base, b_cat_base, r_cat_base = None, "replace", "insert"
            else:
                l_cat_base = b_cat_base = r_cat_base = "replace"

            for idx in range(row_count):
                # Left
                if idx < len(hunk.left_lines):
                    left_specs.append(
                        AlignedLineSpec(
                            text=hunk.left_lines[idx],
                            real_line_index=hunk.left_start + idx,
                            is_phantom=False,
                            hunk_id=hunk.hunk_id,
                            category=l_cat_base,
                            inline_spans=hunk.inline_left.get(idx, []),
                        )
                    )
                else:
                    left_specs.append(
                        AlignedLineSpec("", None, True, hunk.hunk_id, "void")
                    )

                # Center (Common Ancestor)
                if idx < len(hunk.base_lines):
                    base_specs.append(
                        AlignedLineSpec(
                            text=hunk.base_lines[idx],
                            real_line_index=hunk.base_start + idx,
                            is_phantom=False,
                            hunk_id=hunk.hunk_id,
                            category=b_cat_base,
                            is_conflict=is_conflict,
                        )
                    )
                else:
                    base_specs.append(
                        AlignedLineSpec("", None, True, hunk.hunk_id, "void", is_conflict=is_conflict)
                    )

                # Right
                if idx < len(hunk.right_lines):
                    right_specs.append(
                        AlignedLineSpec(
                            text=hunk.right_lines[idx],
                            real_line_index=hunk.right_start + idx,
                            is_phantom=False,
                            hunk_id=hunk.hunk_id,
                            category=r_cat_base,
                            inline_spans=hunk.inline_right.get(idx, []),
                        )
                    )
                else:
                    right_specs.append(
                        AlignedLineSpec("", None, True, hunk.hunk_id, "void")
                    )

            visual_cursor = v_end

        total_visual = max(1, visual_cursor)
        for hunk in result.hunks:
            if hunk.status != MergeConflictStatus.UNCHANGED and hunk.hunk_id in self._hunk_visual_bounds:
                vs, ve = self._hunk_visual_bounds[hunk.hunk_id]
                cat = (
                    "conflict"
                    if hunk.status == MergeConflictStatus.CONFLICT
                    else ("delete" if hunk.status == MergeConflictStatus.LEFT_ONLY else "insert")
                )
                overview_markers.append((vs / total_visual, ve / total_visual, cat))

        self.left_editor.apply_aligned_projection(left_specs, fold_regions)
        self.center_editor.apply_aligned_projection(base_specs, fold_regions)
        self.right_editor.apply_aligned_projection(right_specs, fold_regions)
        self.overview_strip.set_markers(overview_markers)
        self._update_visual_links()

    def _find_visual_row_for_real_line(self, editor: CodeDiffPane, real_line: int) -> int:
        doc = editor.document()
        blk = doc.begin()
        while blk.isValid():
            d = blk.userData()
            if isinstance(d, AlignedBlockUserData) and d.real_line_index == real_line:
                return blk.blockNumber()
            blk = blk.next()
        return max(0, min(doc.blockCount() - 1, real_line))

    def _update_visual_links(self) -> None:
        """Menghitung koordinat kurva Bezier pada baris visual sejajar."""
        sb = self.left_editor.verticalScrollBar()
        total_range = max(1, sb.maximum() + sb.pageStep())
        top_r = sb.value() / float(total_range)
        bot_r = (sb.value() + sb.pageStep()) / float(total_range)
        self.overview_strip.set_viewport(top_r, bot_r)

        if self.mode == "two_way" and self._two_way_result is not None:
            connections: list[HunkVisualConnection] = []
            for hunk in self._two_way_result.hunks:
                if hunk.op == DiffOpType.EQUAL or hunk.hunk_id not in self._hunk_visual_bounds:
                    continue
                v_start, v_end = self._hunk_visual_bounds[hunk.hunk_id]
                l_void, r_void = self._hunk_void_flags.get(hunk.hunk_id, (False, False))
                l_top, l_bot = self.left_editor.visual_y_span(v_start, v_end)
                r_top, r_bot = self.right_editor.visual_y_span(v_start, v_end)
                connections.append(
                    HunkVisualConnection(
                        hunk_id=hunk.hunk_id,
                        category=hunk.op.value,
                        left_top_y=l_top,
                        left_bottom_y=l_bot,
                        right_top_y=r_top,
                        right_bottom_y=r_bot,
                        left_is_void=l_void,
                        right_is_void=r_void,
                        can_copy_left_to_right=not self.right_editor.isReadOnly(),
                        can_copy_right_to_left=not self.left_editor.isReadOnly(),
                    )
                )

            sync_coords: list[tuple[float, float]] = []
            for lnk in self._sync_manager.get_links():
                vl = self._find_visual_row_for_real_line(self.left_editor, lnk.left_line)
                vr = self._find_visual_row_for_real_line(self.right_editor, lnk.right_line)
                ly, _ = self.left_editor.visual_y_span(vl, vl + 1)
                ry, _ = self.right_editor.visual_y_span(vr, vr + 1)
                sync_coords.append((ly + 6.0, ry + 6.0))

            self.canvas_primary.set_connections(connections, sync_coords)

        elif self.mode == "three_way" and self._three_way_result is not None:
            left_conns: list[HunkVisualConnection] = []
            right_conns: list[HunkVisualConnection] = []
            for hunk in self._three_way_result.hunks:
                if hunk.status == MergeConflictStatus.UNCHANGED or hunk.hunk_id not in self._hunk_visual_bounds:
                    continue
                v_start, v_end = self._hunk_visual_bounds[hunk.hunk_id]
                l_top, l_bot = self.left_editor.visual_y_span(v_start, v_end)
                b_top, b_bot = self.center_editor.visual_y_span(v_start, v_end)
                r_top, r_bot = self.right_editor.visual_y_span(v_start, v_end)

                is_conf = hunk.status == MergeConflictStatus.CONFLICT
                if hunk.status in (
                    MergeConflictStatus.LEFT_ONLY,
                    MergeConflictStatus.BOTH_IDENTICAL,
                    MergeConflictStatus.CONFLICT,
                ):
                    left_conns.append(
                        HunkVisualConnection(
                            hunk_id=hunk.hunk_id,
                            category="conflict" if is_conf else "delete",
                            left_top_y=l_top,
                            left_bottom_y=l_bot,
                            right_top_y=b_top,
                            right_bottom_y=b_bot,
                            left_is_void=(len(hunk.left_lines) == 0),
                            right_is_void=(len(hunk.base_lines) == 0),
                            can_copy_left_to_right=True,
                            can_copy_right_to_left=True,
                            is_conflict=is_conf,
                        )
                    )

                if hunk.status in (
                    MergeConflictStatus.RIGHT_ONLY,
                    MergeConflictStatus.BOTH_IDENTICAL,
                    MergeConflictStatus.CONFLICT,
                ):
                    right_conns.append(
                        HunkVisualConnection(
                            hunk_id=hunk.hunk_id,
                            category="conflict" if is_conf else "insert",
                            left_top_y=b_top,
                            left_bottom_y=b_bot,
                            right_top_y=r_top,
                            right_bottom_y=r_bot,
                            left_is_void=(len(hunk.base_lines) == 0),
                            right_is_void=(len(hunk.right_lines) == 0),
                            can_copy_left_to_right=True,
                            can_copy_right_to_left=True,
                            is_conflict=is_conf,
                        )
                    )

            self.canvas_primary.set_connections(left_conns)
            self.canvas_secondary.set_connections(right_conns)

    def _on_overview_jump(self, ratio: float) -> None:
        sb = self.left_editor.verticalScrollBar()
        sb.setValue(int(ratio * sb.maximum()))

    def _on_primary_canvas_copy(self, hunk_id: int, direction: str) -> None:
        if self.mode == "two_way":
            self.apply_two_way_hunk(hunk_id, direction)
        elif self.mode == "three_way":
            self.apply_three_way_hunk(hunk_id, "left" if direction == "left_to_right" else "ancestor_to_left")

    def _on_secondary_canvas_copy(self, hunk_id: int, direction: str) -> None:
        if self.mode == "three_way":
            self.apply_three_way_hunk(hunk_id, "right" if direction == "right_to_left" else "ancestor_to_right")

    def apply_two_way_hunk(self, hunk_id: int, direction: str) -> bool:
        """Menyalin satu blok perubahan antara panel kiri dan kanan pada mode Two-Way."""
        if self._two_way_result is None:
            return False
        target_hunk: DiffHunk | None = next(
            (h for h in self._two_way_result.hunks if h.hunk_id == hunk_id), None
        )
        if target_hunk is None or target_hunk.op == DiffOpType.EQUAL:
            return False

        if direction == "right_to_left" and (self._read_only_left or self.left_editor.isReadOnly()):
            self.statusMessageChanged.emit("Panel Source bersifat Read-Only dan tidak dapat dimodifikasi.")
            return False

        if direction == "left_to_right" and (self._read_only_right or self.right_editor.isReadOnly()):
            self.statusMessageChanged.emit("Panel Target bersifat Read-Only dan tidak dapat dimodifikasi.")
            return False

        new_left, new_right = self._engine.apply_hunk_two_way(
            self.left_editor.get_real_text(),
            self.right_editor.get_real_text(),
            target_hunk,
            direction,
        )
        self.left_editor.set_plain_text_silent(new_left)
        self.right_editor.set_plain_text_silent(new_right)
        self.recompute_diff()
        return True

    def apply_three_way_hunk(self, hunk_id: int, action: str) -> bool:
        """Menyalin perubahan ke/dari panel Common Ancestor (tengah) pada mode Three-Way."""
        if self._three_way_result is None:
            return False
        target: ThreeWayHunk | None = next(
            (h for h in self._three_way_result.hunks if h.hunk_id == hunk_id), None
        )
        if target is None or target.status == MergeConflictStatus.UNCHANGED:
            return False

        left_lines = LinePreProcessor.split_lines(self.left_editor.get_real_text())
        base_lines = LinePreProcessor.split_lines(self.center_editor.get_real_text())
        right_lines = LinePreProcessor.split_lines(self.right_editor.get_real_text())

        if action == "left":
            base_lines[target.base_start : target.base_end] = list(target.left_lines)
            self.center_editor.set_plain_text_silent("\n".join(base_lines))
        elif action == "right":
            base_lines[target.base_start : target.base_end] = list(target.right_lines)
            self.center_editor.set_plain_text_silent("\n".join(base_lines))
        elif action == "ancestor_to_left":
            left_lines[target.left_start : target.left_end] = list(target.base_lines)
            self.left_editor.set_plain_text_silent("\n".join(left_lines))
        elif action == "ancestor_to_right":
            right_lines[target.right_start : target.right_end] = list(target.base_lines)
            self.right_editor.set_plain_text_silent("\n".join(right_lines))
        else:
            return False

        self.recompute_diff()
        return True

    def auto_merge_to_common_ancestor(self) -> tuple[int, int]:
        """Menjalankan penggabungan otomatis non-konflik ke panel tengah (Common Ancestor)."""
        if self.mode != "three_way" or self._three_way_result is None:
            self.statusMessageChanged.emit("Automatic merge hanya tersedia pada mode Three-Way Comparison.")
            return 0, 0

        non_conflicts = sum(
            1
            for h in self._three_way_result.hunks
            if h.status
            in (
                MergeConflictStatus.LEFT_ONLY,
                MergeConflictStatus.RIGHT_ONLY,
                MergeConflictStatus.BOTH_IDENTICAL,
            )
        )
        conflicts = sum(
            1 for h in self._three_way_result.hunks if h.status == MergeConflictStatus.CONFLICT
        )

        merged_text, updated_res = self._engine.auto_merge_to_ancestor(self._three_way_result)
        self.center_editor.set_plain_text_silent(merged_text)
        self._three_way_result = updated_res
        self._apply_three_way_aligned_projection(updated_res)
        self.statsUpdated.emit(updated_res.stats)
        self.statusMessageChanged.emit(
            f"Auto-Merge selesai: {non_conflicts} perubahan digabungkan ke Common Ancestor, "
            f"{conflicts} konflik memerlukan resolusi manual."
        )
        return non_conflicts, conflicts

    def _change_hunks_list(self) -> list[DiffHunk] | list[ThreeWayHunk]:
        if self.mode == "two_way" and self._two_way_result is not None:
            return [h for h in self._two_way_result.hunks if h.op != DiffOpType.EQUAL]
        if self.mode == "three_way" and self._three_way_result is not None:
            return [h for h in self._three_way_result.hunks if h.status != MergeConflictStatus.UNCHANGED]
        return []

    def navigate_next_change(self) -> bool:
        """Melompat ke blok perubahan berikutnya (Next change in comparison)."""
        changes = self._change_hunks_list()
        if not changes:
            self.statusMessageChanged.emit("Tidak ada blok perubahan ditemukan.")
            return False

        self._current_change_idx = (self._current_change_idx + 1) % len(changes)
        hunk = changes[self._current_change_idx]
        if hunk.hunk_id in self._collapsed_hunks:
            self._collapsed_hunks.remove(hunk.hunk_id)
            self.recompute_diff()

        v_start, _ = self._hunk_visual_bounds.get(hunk.hunk_id, (0, 0))
        self.left_editor.scroll_to_visual_line(v_start)
        self.right_editor.scroll_to_visual_line(v_start)
        if self.mode == "three_way":
            self.center_editor.scroll_to_visual_line(v_start)

        self.statusMessageChanged.emit(f"Change {self._current_change_idx + 1} of {len(changes)}")
        return True

    def navigate_prev_change(self) -> bool:
        """Melompat ke blok perubahan sebelumnya (Previous change in comparison)."""
        changes = self._change_hunks_list()
        if not changes:
            self.statusMessageChanged.emit("Tidak ada blok perubahan ditemukan.")
            return False

        self._current_change_idx = (self._current_change_idx - 1) % len(changes)
        hunk = changes[self._current_change_idx]
        if hunk.hunk_id in self._collapsed_hunks:
            self._collapsed_hunks.remove(hunk.hunk_id)
            self.recompute_diff()

        v_start, _ = self._hunk_visual_bounds.get(hunk.hunk_id, (0, 0))
        self.left_editor.scroll_to_visual_line(v_start)
        self.right_editor.scroll_to_visual_line(v_start)
        if self.mode == "three_way":
            self.center_editor.scroll_to_visual_line(v_start)

        self.statusMessageChanged.emit(f"Change {self._current_change_idx + 1} of {len(changes)}")
        return True

    def copy_current_hunk(self, direction: str) -> bool:
        """Menyalin blok perubahan yang sedang aktif atau di bawah kursor."""
        changes = self._change_hunks_list()
        if not changes:
            return False
        if 0 <= self._current_change_idx < len(changes):
            hunk = changes[self._current_change_idx]
        else:
            cursor_hunk_id = self._find_hunk_at_cursor()
            hunk = next((h for h in changes if h.hunk_id == cursor_hunk_id), changes[0])

        if self.mode == "two_way":
            return self.apply_two_way_hunk(hunk.hunk_id, direction)
        return self.apply_three_way_hunk(hunk.hunk_id, "left" if direction == "left_to_right" else "right")

    def _find_hunk_at_cursor(self) -> int | None:
        for pane in (self.left_editor, self.center_editor, self.right_editor):
            if pane.hasFocus():
                data = pane.textCursor().block().userData()
                if isinstance(data, AlignedBlockUserData):
                    return data.hunk_id
        data = self.left_editor.textCursor().block().userData()
        if isinstance(data, AlignedBlockUserData):
            return data.hunk_id
        return None

    def toggle_hunk_fold(self, hunk_id: int) -> None:
        """Melipat atau membentangkan satu blok kode secara serempak di semua panel."""
        if hunk_id in self._collapsed_hunks:
            self._collapsed_hunks.remove(hunk_id)
        else:
            self._collapsed_hunks.add(hunk_id)
        self.recompute_diff()

    def collapse_current_block(self) -> None:
        hunk_id = self._find_hunk_at_cursor()
        if hunk_id is not None:
            self._collapsed_hunks.add(hunk_id)
            self.recompute_diff()

    def expand_current_block(self) -> None:
        hunk_id = self._find_hunk_at_cursor()
        if hunk_id is not None and hunk_id in self._collapsed_hunks:
            self._collapsed_hunks.remove(hunk_id)
            self.recompute_diff()

    def collapse_all_unchanged(self) -> None:
        """Melipat seluruh blok kode yang tidak berubah (unchanged) sekaligus."""
        if self.mode == "two_way" and self._two_way_result is not None:
            for h in self._two_way_result.hunks:
                if h.op == DiffOpType.EQUAL and (h.left_end - h.left_start) > 2:
                    self._collapsed_hunks.add(h.hunk_id)
        elif self.mode == "three_way" and self._three_way_result is not None:
            for h in self._three_way_result.hunks:
                if h.status == MergeConflictStatus.UNCHANGED and (h.base_end - h.base_start) > 2:
                    self._collapsed_hunks.add(h.hunk_id)
        self.recompute_diff()

    def expand_all(self) -> None:
        """Membentangkan seluruh blok kode yang terlipat sekaligus."""
        self._collapsed_hunks.clear()
        self.recompute_diff()

    def add_sync_link_at_cursors(self) -> SyncLink:
        """Menambahkan titik jangkar Synchronization Link pada baris nyata kursor kiri & kanan."""
        left_ln = self.left_editor.current_real_line()
        right_ln = self.right_editor.current_real_line()
        center_ln = self.center_editor.current_real_line() if self.mode == "three_way" else None
        link = self._sync_manager.add_link(left_ln, right_ln, center_line=center_ln)
        self.recompute_diff()
        self.statusMessageChanged.emit(f"Sync Anchor ditambahkan: Baris Kiri {left_ln + 1} ↔ Kanan {right_ln + 1}")
        return link

    def clear_sync_links(self) -> None:
        """Menghapus seluruh Synchronization Links."""
        self._sync_manager.clear()
        self.recompute_diff()
        self.statusMessageChanged.emit("Seluruh Sync Anchors telah dihapus.")

    def save_pane_to_disk(self, which: str) -> str:
        """Menyimpan teks nyata panel ('left', 'center', atau 'right') ke berkas disk tanpa baris void."""
        from pathlib import Path

        if which == "left":
            if self.mode == "two_way" and (self._read_only_left or self.left_editor.isReadOnly()):
                raise PermissionError("Panel Source bersifat Read-Only dan tidak dapat dimodifikasi.")
            if not self.left_path or "::" in self.left_path:
                raise ValueError("Path simpan panel kiri tidak tersedia atau berasal dari arsip read-only.")
            Path(self.left_path).write_text(self.left_editor.get_real_text(), encoding="utf-8")
            return self.left_path
        if which == "center":
            if not self.center_path or "::" in self.center_path:
                raise ValueError("Path simpan panel Common Ancestor tidak tersedia.")
            Path(self.center_path).write_text(self.center_editor.get_real_text(), encoding="utf-8")
            return self.center_path
        if which == "right":
            if self.mode == "two_way" and (self._read_only_right or self.right_editor.isReadOnly()):
                raise PermissionError("Panel Target bersifat Read-Only dan tidak dapat dimodifikasi.")
            if not self.right_path or "::" in self.right_path:
                raise ValueError("Path simpan panel kanan tidak tersedia atau berasal dari arsip read-only.")
            Path(self.right_path).write_text(self.right_editor.get_real_text(), encoding="utf-8")
            return self.right_path
        raise ValueError(f"Panel tidak dikenal: {which}")