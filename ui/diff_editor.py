"""Side-by-side 2-way diff & one-way merge editor widget with folding, Bezier connectors, and minimap."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QTextBlock,
    QTextBlockUserData,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QSizePolicy,
    QTextEdit,
    QToolTip,
    QWidget,
)

from core.diff_engine import AlignedRow, DiffEngine, DiffHunk, DiffResult, FoldRegion, InlineSpan
from core.filters import FilterConfig


@dataclass(frozen=True)
class EditorThemeColors:
    """Color palette used by custom QPainter elements in dark and light themes."""

    editor_bg: QColor
    editor_fg: QColor
    gutter_bg: QColor
    gutter_fg: QColor
    gutter_active_fg: QColor
    gutter_border: QColor
    current_line_bg: QColor
    spacer_bg: QColor
    spacer_hatch: QColor
    # Diff row tints
    replace_line_bg: QColor
    replace_inline_bg: QColor
    insert_line_bg: QColor
    insert_inline_bg: QColor
    delete_line_bg: QColor
    delete_inline_bg: QColor
    # Hunk connectors & active focus
    replace_ribbon: QColor
    insert_ribbon: QColor
    delete_ribbon: QColor
    active_hunk_border: QColor
    merge_btn_bg: QColor
    merge_btn_hover: QColor
    merge_btn_fg: QColor
    fold_badge_bg: QColor
    fold_badge_fg: QColor
    bridge_bg: QColor


DARK_EDITOR_COLORS = EditorThemeColors(
    editor_bg=QColor("#1E1E1E"),
    editor_fg=QColor("#D4D4D4"),
    gutter_bg=QColor("#232326"),
    gutter_fg=QColor("#6E7681"),
    gutter_active_fg=QColor("#C9D1D9"),
    gutter_border=QColor("#333337"),
    current_line_bg=QColor(255, 255, 255, 14),
    spacer_bg=QColor("#18181A"),
    spacer_hatch=QColor(255, 255, 255, 18),
    replace_line_bg=QColor(210, 153, 34, 38),
    replace_inline_bg=QColor(227, 179, 65, 92),
    insert_line_bg=QColor(46, 160, 67, 42),
    insert_inline_bg=QColor(63, 185, 80, 95),
    delete_line_bg=QColor(248, 81, 73, 42),
    delete_inline_bg=QColor(248, 81, 73, 95),
    replace_ribbon=QColor(210, 153, 34, 85),
    insert_ribbon=QColor(46, 160, 67, 85),
    delete_ribbon=QColor(248, 81, 73, 85),
    active_hunk_border=QColor("#0078D4"),
    merge_btn_bg=QColor("#094771"),
    merge_btn_hover=QColor("#0078D4"),
    merge_btn_fg=QColor("#FFFFFF"),
    fold_badge_bg=QColor("#2D2D30"),
    fold_badge_fg=QColor("#9CDCFE"),
    bridge_bg=QColor("#1B1B1D"),
)

LIGHT_EDITOR_COLORS = EditorThemeColors(
    editor_bg=QColor("#FFFFFF"),
    editor_fg=QColor("#1F2328"),
    gutter_bg=QColor("#F6F8FA"),
    gutter_fg=QColor("#8C959F"),
    gutter_active_fg=QColor("#1F2328"),
    gutter_border=QColor("#E1E4E8"),
    current_line_bg=QColor(0, 103, 192, 14),
    spacer_bg=QColor("#F3F4F6"),
    spacer_hatch=QColor(0, 0, 0, 18),
    replace_line_bg=QColor(255, 211, 61, 58),
    replace_inline_bg=QColor(245, 158, 11, 105),
    insert_line_bg=QColor(46, 160, 67, 42),
    insert_inline_bg=QColor(34, 197, 94, 95),
    delete_line_bg=QColor(248, 81, 73, 40),
    delete_inline_bg=QColor(239, 68, 68, 90),
    replace_ribbon=QColor(217, 119, 6, 70),
    insert_ribbon=QColor(22, 163, 74, 70),
    delete_ribbon=QColor(220, 38, 38, 70),
    active_hunk_border=QColor("#0067C0"),
    merge_btn_bg=QColor("#DBEAFE"),
    merge_btn_hover=QColor("#0067C0"),
    merge_btn_fg=QColor("#004A8F"),
    fold_badge_bg=QColor("#E5E7EB"),
    fold_badge_fg=QColor("#005A9E"),
    bridge_bg=QColor("#F3F4F6"),
)


class RowBlockData(QTextBlockUserData):
    """Metadata attached to each QTextBlock in Source and Target panes."""

    def __init__(
        self,
        row_index: int,
        is_spacer: bool,
        line_no: int | None,
        status: str,
        hunk_id: int | None,
        spans: list[InlineSpan],
        fold_region_id: int | None = None,
        is_fold_header: bool = False,
        folded_count: int = 0,
    ) -> None:
        super().__init__()
        self.row_index = row_index
        self.is_spacer = is_spacer
        self.line_no = line_no
        self.status = status
        self.hunk_id = hunk_id
        self.spans = spans
        self.fold_region_id = fold_region_id
        self.is_fold_header = is_fold_header
        self.folded_count = folded_count


class EditorGutter(QWidget):
    """Custom margin displaying line numbers, fold toggles, and single-line merge buttons."""

    def __init__(self, editor: CodeDiffPane) -> None:
        super().__init__(editor)
        self.editor = editor
        self.setMouseTracking(True)
        self._hovered_row: int | None = None

    def sizeHint(self) -> QSize:
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self.editor.paint_gutter(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        row_idx = self.editor.row_at_y(int(event.position().y()))
        if row_idx != self._hovered_row:
            self._hovered_row = row_idx
            self.update()
        self.editor.handle_gutter_hover(int(event.position().x()), int(event.position().y()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: object) -> None:
        self._hovered_row = None
        self.update()
        super().leaveEvent(event)  # type: ignore[arg-type]

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.handle_gutter_click(
                int(event.position().x()),
                int(event.position().y()),
            )
        super().mousePressEvent(event)


class CodeDiffPane(QPlainTextEdit):
    """Single side of the 2-way diff viewer (Editable Source or Read-Only Target)."""

    merge_row_requested = pyqtSignal(int)
    merge_hunk_requested = pyqtSignal(int)
    fold_toggle_requested = pyqtSignal(int)
    hunk_focused = pyqtSignal(int)

    def __init__(
        self,
        role: Literal["source", "target"],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.role = role
        self.colors: EditorThemeColors = DARK_EDITOR_COLORS
        self.active_hunk_id: int | None = None
        self._suppress_change_signal = False
        self._gutter_hit_targets: list[tuple[QRect, str, int]] = []

        self.setReadOnly(role == "target")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QFrame.Shape.NoFrame)

        mono_font = QFont("JetBrains Mono")
        mono_font.setStyleHint(QFont.StyleHint.Monospace)
        mono_font.setFamilies(["JetBrains Mono", "Consolas", "Cascadia Code", "Courier New"])
        mono_font.setPointSize(10)
        self.setFont(mono_font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

        self.gutter = EditorGutter(self)
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter_area)
        self.cursorPositionChanged.connect(self._on_cursor_moved)

        self._update_gutter_width(0)

    def set_theme_colors(self, colors: EditorThemeColors) -> None:
        self.colors = colors
        self.setStyleSheet(
            f"QPlainTextEdit {{"
            f"  background-color: {colors.editor_bg.name()};"
            f"  color: {colors.editor_fg.name()};"
            f"  selection-background-color: #264F78;"
            f"}}"
        )
        self.refresh_highlights()
        self.gutter.update()
        self.viewport().update()

    def gutter_width(self) -> int:
        digits = max(4, len(str(max(1, self.blockCount()))))
        num_width = self.fontMetrics().horizontalAdvance("9") * digits
        # Extra space for fold indicator (18px) and merge action button on Target (24px)
        action_space = 44 if self.role == "target" else 22
        return 14 + num_width + action_space

    def _update_gutter_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _update_gutter_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width(0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # If the user types while the cursor sits on a visual spacer line in the editable Source,
        # promote that block to a real line so their edit is preserved cleanly.
        if not self.isReadOnly() and event.text() and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            block = self.textCursor().block()
            data = block.userData()
            if isinstance(data, RowBlockData) and data.is_spacer:
                data.is_spacer = False
                data.status = "insert"
        super().keyPressEvent(event)

    def extract_real_text(self, eol_style: str = "LF") -> str:
        """Reconstruct real file text by skipping visual alignment spacer blocks."""
        lines: list[str] = []
        block = self.document().begin()
        while block.isValid():
            data = block.userData()
            if not isinstance(data, RowBlockData) or not data.is_spacer:
                lines.append(block.text())
            block = block.next()
        sep = "\r\n" if eol_style == "CRLF" else "\n"
        return sep.join(lines)

    def _on_cursor_moved(self) -> None:
        block = self.textCursor().block()
        data = block.userData()
        if isinstance(data, RowBlockData) and data.hunk_id is not None:
            if data.hunk_id != self.active_hunk_id:
                self.active_hunk_id = data.hunk_id
                self.hunk_focused.emit(data.hunk_id)
        self.refresh_highlights()
        self.gutter.update()

    def refresh_highlights(self) -> None:
        """Apply full-width diff row highlights and intra-line character highlights."""
        selections: list[QTextEdit.ExtraSelection] = []
        cursor_block_num = self.textCursor().blockNumber()

        block = self.document().begin()
        while block.isValid():
            if not block.isVisible():
                block = block.next()
                continue

            data = block.userData()
            if isinstance(data, RowBlockData):
                line_bg: QColor | None = None
                inline_bg: QColor | None = None

                if data.is_spacer:
                    line_bg = self.colors.spacer_bg
                elif data.status == "replace":
                    line_bg = self.colors.replace_line_bg
                    inline_bg = self.colors.replace_inline_bg
                elif data.status == "insert":
                    line_bg = self.colors.insert_line_bg
                    inline_bg = self.colors.insert_inline_bg
                elif data.status == "delete":
                    line_bg = self.colors.delete_line_bg
                    inline_bg = self.colors.delete_inline_bg
                elif block.blockNumber() == cursor_block_num:
                    line_bg = self.colors.current_line_bg

                if line_bg is not None:
                    sel = QTextEdit.ExtraSelection()
                    sel.format.setBackground(line_bg)
                    sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                    tc = QTextCursor(block)
                    tc.clearSelection()
                    sel.cursor = tc
                    selections.append(sel)

                if inline_bg is not None and data.spans:
                    block_pos = block.position()
                    block_len = len(block.text())
                    for span in data.spans:
                        start = max(0, min(span.start, block_len))
                        end = max(start, min(span.end, block_len))
                        if end > start:
                            inline_sel = QTextEdit.ExtraSelection()
                            inline_sel.format.setBackground(inline_bg)
                            inline_sel.format.setFontWeight(QFont.Weight.DemiBold)
                            tc = QTextCursor(self.document())
                            tc.setPosition(block_pos + start)
                            tc.setPosition(block_pos + end, QTextCursor.MoveMode.KeepAnchor)
                            inline_sel.cursor = tc
                            selections.append(inline_sel)

            block = block.next()

        self.setExtraSelections(selections)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        # Paint subtle diagonal hatch on spacer rows and fold summary pills on collapsed headers
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        vp_width = self.viewport().width()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                data = block.userData()
                if isinstance(data, RowBlockData):
                    row_rect = QRect(0, top, vp_width, bottom - top)
                    if data.is_spacer:
                        hatch_brush = QBrush(self.colors.spacer_hatch, Qt.BrushStyle.BDiagPattern)
                        painter.fillRect(row_rect, hatch_brush)

                    if data.is_fold_header and data.folded_count > 0:
                        badge_text = f" ⋯ {data.folded_count} identical lines folded (click gutter to expand) "
                        fm = painter.fontMetrics()
                        bw = fm.horizontalAdvance(badge_text) + 12
                        bh = max(14, (bottom - top) - 4)
                        bx = min(vp_width - bw - 12, max(12, fm.horizontalAdvance(block.text()) + 24))
                        by = top + ((bottom - top) - bh) // 2
                        badge_rect = QRectF(bx, by, bw, bh)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(self.colors.fold_badge_bg)
                        painter.drawRoundedRect(badge_rect, 4, 4)
                        painter.setPen(self.colors.fold_badge_fg)
                        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

                    if (
                        self.active_hunk_id is not None
                        and data.hunk_id == self.active_hunk_id
                    ):
                        pen = QPen(self.colors.active_hunk_border, 2)
                        painter.setPen(pen)
                        painter.drawLine(0, top, 0, bottom)

            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())

        painter.end()

    def paint_gutter(self, event: QPaintEvent) -> None:
        painter = QPainter(self.gutter)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(event.rect(), self.colors.gutter_bg)

        self._gutter_hit_targets.clear()

        gw = self.gutter.width()
        painter.setPen(self.colors.gutter_border)
        painter.drawLine(gw - 1, event.rect().top(), gw - 1, event.rect().bottom())

        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        cursor_block_num = self.textCursor().blockNumber()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                row_h = bottom - top
                data = block.userData()
                is_current = block.blockNumber() == cursor_block_num

                if isinstance(data, RowBlockData):
                    # Status accent stripe on left edge of gutter
                    if data.status == "replace":
                        painter.fillRect(0, top, 3, row_h, self.colors.replace_inline_bg)
                    elif data.status == "insert":
                        painter.fillRect(0, top, 3, row_h, self.colors.insert_inline_bg)
                    elif data.status == "delete":
                        painter.fillRect(0, top, 3, row_h, self.colors.delete_inline_bg)

                    # Line number
                    num_right = gw - (42 if self.role == "target" else 22)
                    line_str = str(data.line_no) if data.line_no is not None else "·"
                    painter.setPen(
                        self.colors.gutter_active_fg if is_current else self.colors.gutter_fg
                    )
                    painter.drawText(
                        4,
                        top,
                        max(10, num_right - 4),
                        row_h,
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                        line_str,
                    )

                    # Fold toggle icon
                    if data.fold_region_id is not None:
                        fold_rect = QRect(num_right + 3, top + 2, 16, max(12, row_h - 4))
                        glyph = "▸" if data.is_fold_header else "▾"
                        painter.setPen(self.colors.fold_badge_fg)
                        painter.drawText(fold_rect, Qt.AlignmentFlag.AlignCenter, glyph)
                        self._gutter_hit_targets.append((fold_rect, "fold", data.fold_region_id))

                    # One-way single-line merge button on Target pane for changed rows
                    if self.role == "target" and data.status in ("replace", "insert", "delete"):
                        btn_rect = QRect(gw - 22, top + 2, 18, max(12, row_h - 4))
                        is_hovered = self.gutter._hovered_row == data.row_index
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(
                            self.colors.merge_btn_hover if is_hovered else self.colors.merge_btn_bg
                        )
                        painter.drawRoundedRect(QRectF(btn_rect), 3.0, 3.0)
                        painter.setPen(
                            QColor("#FFFFFF") if is_hovered else self.colors.merge_btn_fg
                        )
                        painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, "←")
                        self._gutter_hit_targets.append((btn_rect, "merge_row", data.row_index))

            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())

        painter.end()

    def row_at_y(self, y: int) -> int | None:
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        while block.isValid():
            if block.isVisible() and top <= y <= bottom:
                data = block.userData()
                return data.row_index if isinstance(data, RowBlockData) else None
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
        return None

    def handle_gutter_hover(self, x: int, y: int) -> None:
        for rect, kind, _target_id in self._gutter_hit_targets:
            if rect.contains(x, y):
                self.gutter.setCursor(Qt.CursorShape.PointingHandCursor)
                if kind == "merge_row":
                    QToolTip.showText(
                        self.gutter.mapToGlobal(rect.center()),
                        "Merge this single line into Source (Target → Source)",
                    )
                elif kind == "fold":
                    QToolTip.showText(
                        self.gutter.mapToGlobal(rect.center()),
                        "Toggle unchanged context fold",
                    )
                return
        self.gutter.setCursor(Qt.CursorShape.ArrowCursor)

    def handle_gutter_click(self, x: int, y: int) -> None:
        for rect, kind, target_id in self._gutter_hit_targets:
            if rect.contains(x, y):
                if kind == "merge_row":
                    self.merge_row_requested.emit(target_id)
                elif kind == "fold":
                    self.fold_toggle_requested.emit(target_id)
                return


class DiffConnectorBridge(QWidget):
    """Central Araxis-style Bezier ribbon connector with per-hunk merge controls."""

    merge_hunk_requested = pyqtSignal(int)
    hunk_selected = pyqtSignal(int)

    def __init__(
        self,
        source_pane: CodeDiffPane,
        target_pane: CodeDiffPane,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.source_pane = source_pane
        self.target_pane = target_pane
        self.colors: EditorThemeColors = DARK_EDITOR_COLORS
        self.hunks: list[DiffHunk] = []
        self.active_hunk_id: int | None = None
        self._hovered_hunk_id: int | None = None
        self._merge_buttons: list[tuple[QRectF, int]] = []
        self._ribbon_paths: list[tuple[QPainterPath, int]] = []

        self.setFixedWidth(46)
        self.setMouseTracking(True)

    def set_theme_colors(self, colors: EditorThemeColors) -> None:
        self.colors = colors
        self.update()

    def set_hunks(self, hunks: list[DiffHunk], active_hunk_id: int | None) -> None:
        self.hunks = hunks
        self.active_hunk_id = active_hunk_id
        self.update()

    def _block_y_span(self, pane: CodeDiffPane, row_start: int, row_end: int) -> tuple[float, float] | None:
        doc = pane.document()
        if row_start >= doc.blockCount():
            return None
        b_start = doc.findBlockByNumber(row_start)
        b_end = doc.findBlockByNumber(max(row_start, row_end - 1))
        if not b_start.isValid() or not b_end.isValid():
            return None
        if not b_start.isVisible() and not b_end.isVisible():
            return None

        top = pane.blockBoundingGeometry(b_start).translated(pane.contentOffset()).top()
        bottom = pane.blockBoundingGeometry(b_end).translated(pane.contentOffset()).bottom()
        return float(top), float(max(top + 4.0, bottom))

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), self.colors.bridge_bg)

        w = float(self.width())
        h = float(self.height())
        painter.setPen(self.colors.gutter_border)
        painter.drawLine(0, 0, 0, int(h))
        painter.drawLine(int(w - 1), 0, int(w - 1), int(h))

        self._merge_buttons.clear()
        self._ribbon_paths.clear()

        for hunk in self.hunks:
            src_span = self._block_y_span(self.source_pane, hunk.row_start, hunk.row_end)
            tgt_span = self._block_y_span(self.target_pane, hunk.row_start, hunk.row_end)
            if src_span is None or tgt_span is None:
                continue

            s_top, s_bot = src_span
            t_top, t_bot = tgt_span
            if max(s_bot, t_bot) < -20 or min(s_top, t_top) > h + 20:
                continue

            path = QPainterPath()
            path.moveTo(0.0, s_top)
            path.cubicTo(w * 0.45, s_top, w * 0.55, t_top, w, t_top)
            path.lineTo(w, t_bot)
            path.cubicTo(w * 0.55, t_bot, w * 0.45, s_bot, 0.0, s_bot)
            path.closeSubpath()

            if hunk.status == "replace":
                fill = QColor(self.colors.replace_ribbon)
            elif hunk.status == "insert":
                fill = QColor(self.colors.insert_ribbon)
            else:
                fill = QColor(self.colors.delete_ribbon)

            is_active = hunk.hunk_id == self.active_hunk_id
            is_hovered = hunk.hunk_id == self._hovered_hunk_id
            if is_active or is_hovered:
                fill.setAlpha(min(220, fill.alpha() + 65))

            painter.setPen(
                QPen(self.colors.active_hunk_border, 1.5) if is_active else Qt.PenStyle.NoPen
            )
            painter.setBrush(fill)
            painter.drawPath(path)
            self._ribbon_paths.append((path, hunk.hunk_id))

            # Draw central hunk-merge pill button (⇐)
            mid_y = ((s_top + s_bot) * 0.5 + (t_top + t_bot) * 0.5) * 0.5
            btn_w, btn_h = 26.0, 20.0
            btn_rect = QRectF((w - btn_w) * 0.5, mid_y - btn_h * 0.5, btn_w, btn_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                self.colors.merge_btn_hover if is_hovered else self.colors.merge_btn_bg
            )
            painter.drawRoundedRect(btn_rect, 4.0, 4.0)
            painter.setPen(QColor("#FFFFFF") if is_hovered else self.colors.merge_btn_fg)
            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, "⇐")
            self._merge_buttons.append((btn_rect, hunk.hunk_id))

        painter.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hovered: int | None = None
        for rect, hunk_id in self._merge_buttons:
            if rect.contains(pos):
                hovered = hunk_id
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                QToolTip.showText(
                    self.mapToGlobal(rect.center().toPoint()),
                    f"Merge Hunk #{hunk_id + 1} (Target → Source)",
                )
                break

        if hovered is None:
            for path, hunk_id in self._ribbon_paths:
                if path.contains(pos):
                    hovered = hunk_id
                    self.setCursor(Qt.CursorShape.PointingHandCursor)
                    break

        if hovered is None:
            self.setCursor(Qt.CursorShape.ArrowCursor)

        if hovered != self._hovered_hunk_id:
            self._hovered_hunk_id = hovered
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for rect, hunk_id in self._merge_buttons:
                if rect.contains(pos):
                    self.merge_hunk_requested.emit(hunk_id)
                    return
            for path, hunk_id in self._ribbon_paths:
                if path.contains(pos):
                    self.hunk_selected.emit(hunk_id)
                    return
        super().mousePressEvent(event)


class DiffOverviewBar(QWidget):
    """Full-document diff overview minimap bar for instant visual scanning and jumping."""

    row_clicked = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.colors: EditorThemeColors = DARK_EDITOR_COLORS
        self.rows: list[AlignedRow] = []
        self.viewport_fraction: tuple[float, float] = (0.0, 1.0)
        self.setFixedWidth(14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Diff Overview Map — click to jump")

    def set_theme_colors(self, colors: EditorThemeColors) -> None:
        self.colors = colors
        self.update()

    def set_data(self, rows: list[AlignedRow]) -> None:
        self.rows = rows
        self.update()

    def set_viewport_fraction(self, start_frac: float, end_frac: float) -> None:
        self.viewport_fraction = (max(0.0, start_frac), min(1.0, end_frac))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.colors.gutter_bg)

        w = self.width()
        h = self.height()
        total = len(self.rows)
        if total == 0:
            painter.end()
            return

        for row in self.rows:
            if row.status == "equal":
                continue
            y = int((row.row_index / total) * h)
            band_h = max(2, int(h / total) + 1)
            if row.status == "replace":
                color = self.colors.replace_inline_bg
            elif row.status == "insert":
                color = self.colors.insert_inline_bg
            else:
                color = self.colors.delete_inline_bg
            painter.fillRect(2, y, w - 4, band_h, color)

        # Viewport lens
        vp_top = int(self.viewport_fraction[0] * h)
        vp_bot = max(vp_top + 8, int(self.viewport_fraction[1] * h))
        painter.setPen(QPen(self.colors.active_hunk_border, 1))
        painter.setBrush(QColor(255, 255, 255, 22))
        painter.drawRect(0, vp_top, w - 1, vp_bot - vp_top)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rows:
            frac = max(0.0, min(1.0, event.position().y() / max(1, self.height())))
            target_row = int(frac * (len(self.rows) - 1))
            self.row_clicked.emit(target_row)
        super().mousePressEvent(event)


class DiffEditorWidget(QWidget):
    """Complete side-by-side 2-way comparison and controlled one-way merge widget."""

    diff_updated = pyqtSignal(object)  # Emits DiffResult
    source_modified = pyqtSignal(bool)
    merge_hunk_requested = pyqtSignal(int)
    merge_row_requested = pyqtSignal(int)
    active_hunk_changed = pyqtSignal(int, int)  # (current_1_based, total_hunks)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = DiffEngine(context_lines=3)
        self.filter_config = FilterConfig()
        self.diff_result: DiffResult | None = None
        self.folding_enabled = True
        self.active_hunk_id: int | None = None
        self._is_dirty = False
        self._syncing_scroll = False

        self.source_pane = CodeDiffPane(role="source", parent=self)
        self.target_pane = CodeDiffPane(role="target", parent=self)
        self.bridge = DiffConnectorBridge(self.source_pane, self.target_pane, parent=self)
        self.overview_bar = DiffOverviewBar(parent=self)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.source_pane, stretch=1)
        layout.addWidget(self.bridge, stretch=0)
        layout.addWidget(self.target_pane, stretch=1)
        layout.addWidget(self.overview_bar, stretch=0)

        # Debounced live re-diff timer when the user edits the Source buffer manually
        self._live_diff_timer = QTimer(self)
        self._live_diff_timer.setSingleShot(True)
        self._live_diff_timer.setInterval(320)
        self._live_diff_timer.timeout.connect(self._on_live_source_edited)

        self.source_pane.textChanged.connect(self._schedule_live_rediff)
        self.source_pane.fold_toggle_requested.connect(self.toggle_fold_region)
        self.target_pane.fold_toggle_requested.connect(self.toggle_fold_region)
        self.target_pane.merge_row_requested.connect(self.merge_row_requested.emit)
        self.bridge.merge_hunk_requested.connect(self.merge_hunk_requested.emit)
        self.bridge.hunk_selected.connect(self.jump_to_hunk)
        self.overview_bar.row_clicked.connect(self.scroll_to_row)

        self.source_pane.hunk_focused.connect(self._set_active_hunk)
        self.target_pane.hunk_focused.connect(self._set_active_hunk)

        # Synchronized vertical and horizontal scrollbars
        self.source_pane.verticalScrollBar().valueChanged.connect(self._sync_from_source_vscroll)
        self.target_pane.verticalScrollBar().valueChanged.connect(self._sync_from_target_vscroll)
        self.source_pane.horizontalScrollBar().valueChanged.connect(self._sync_from_source_hscroll)
        self.target_pane.horizontalScrollBar().valueChanged.connect(self._sync_from_target_hscroll)

    def set_theme(self, theme_name: str) -> None:
        colors = DARK_EDITOR_COLORS if theme_name == "dark" else LIGHT_EDITOR_COLORS
        self.source_pane.set_theme_colors(colors)
        self.target_pane.set_theme_colors(colors)
        self.bridge.set_theme_colors(colors)
        self.overview_bar.set_theme_colors(colors)

    def set_filter_config(self, config: FilterConfig) -> None:
        self.filter_config = config
        self.recompute_diff(preserve_scroll=True)

    def set_folding_enabled(self, enabled: bool) -> None:
        self.folding_enabled = enabled
        if self.diff_result is not None:
            for region in self.diff_result.fold_regions:
                region.collapsed = enabled
            self._apply_fold_visibility()

    def load_buffers(
        self,
        source_text: str,
        target_text: str,
        mark_dirty: bool = False,
        preserve_scroll: bool = False,
    ) -> DiffResult:
        """Load Source and Target texts, align rows, render highlights, and emit DiffResult."""
        saved_vscroll = self.source_pane.verticalScrollBar().value() if preserve_scroll else 0
        saved_hscroll = self.source_pane.horizontalScrollBar().value() if preserve_scroll else 0
        saved_cursor_line = self.source_pane.textCursor().blockNumber() if preserve_scroll else 0

        result = self.engine.compute_diff(
            source_text=source_text,
            target_text=target_text,
            filter_config=self.filter_config,
        )
        for region in result.fold_regions:
            region.collapsed = self.folding_enabled

        self.diff_result = result
        self._populate_panes(result)
        self._apply_fold_visibility()

        self.set_dirty(mark_dirty)
        self.overview_bar.set_data(result.rows)

        if result.hunks:
            next_hunk = (
                self.active_hunk_id
                if (self.active_hunk_id is not None and self.active_hunk_id < len(result.hunks))
                else 0
            )
            self._set_active_hunk(next_hunk, scroll=not preserve_scroll)
        else:
            self.active_hunk_id = None
            self.source_pane.active_hunk_id = None
            self.target_pane.active_hunk_id = None
            self.bridge.set_hunks([], None)
            self.active_hunk_changed.emit(0, 0)

        if preserve_scroll:
            doc = self.source_pane.document()
            if doc.blockCount() > 0:
                target_block = doc.findBlockByNumber(min(saved_cursor_line, doc.blockCount() - 1))
                if target_block.isValid():
                    tc = QTextCursor(target_block)
                    self.source_pane.setTextCursor(tc)
            self.source_pane.verticalScrollBar().setValue(saved_vscroll)
            self.target_pane.verticalScrollBar().setValue(saved_vscroll)
            self.source_pane.horizontalScrollBar().setValue(saved_hscroll)
            self.target_pane.horizontalScrollBar().setValue(saved_hscroll)

        self._update_overview_viewport()
        self.diff_updated.emit(result)
        return result

    def recompute_diff(self, preserve_scroll: bool = True) -> DiffResult:
        """Re-run diff using current buffer contents."""
        src_text = self.get_source_text()
        tgt_text = self.get_target_text()
        return self.load_buffers(
            src_text,
            tgt_text,
            mark_dirty=self._is_dirty,
            preserve_scroll=preserve_scroll,
        )

    def get_source_text(self) -> str:
        eol = self.diff_result.source_eol if self.diff_result else "LF"
        return self.source_pane.extract_real_text(eol_style=eol)

    def get_target_text(self) -> str:
        eol = self.diff_result.target_eol if self.diff_result else "LF"
        return self.target_pane.extract_real_text(eol_style=eol)

    def is_dirty(self) -> bool:
        return self._is_dirty

    def set_dirty(self, dirty: bool) -> None:
        if self._is_dirty != dirty:
            self._is_dirty = dirty
            self.source_modified.emit(dirty)
        else:
            self.source_modified.emit(dirty)

    def _populate_panes(self, result: DiffResult) -> None:
        self.source_pane._suppress_change_signal = True
        self.target_pane._suppress_change_signal = True

        try:
            src_lines = [row.source_text for row in result.rows]
            tgt_lines = [row.target_text for row in result.rows]

            self.source_pane.setPlainText("\n".join(src_lines))
            self.target_pane.setPlainText("\n".join(tgt_lines))

            row_to_fold: dict[int, FoldRegion] = {}
            for region in result.fold_regions:
                for r_idx in range(region.row_start, region.row_end):
                    row_to_fold[r_idx] = region

            src_doc = self.source_pane.document()
            tgt_doc = self.target_pane.document()

            for idx, row in enumerate(result.rows):
                region = row_to_fold.get(idx)
                fold_id = region.fold_id if region is not None else None
                is_header = region is not None and idx == region.row_start
                folded_cnt = region.line_count if is_header and region is not None else 0

                s_block = src_doc.findBlockByNumber(idx)
                if s_block.isValid():
                    s_block.setUserData(
                        RowBlockData(
                            row_index=idx,
                            is_spacer=row.is_source_spacer,
                            line_no=row.source_line_no,
                            status=row.status,
                            hunk_id=row.hunk_id,
                            spans=row.source_spans,
                            fold_region_id=fold_id,
                            is_fold_header=is_header,
                            folded_count=folded_cnt,
                        )
                    )

                t_block = tgt_doc.findBlockByNumber(idx)
                if t_block.isValid():
                    t_block.setUserData(
                        RowBlockData(
                            row_index=idx,
                            is_spacer=row.is_target_spacer,
                            line_no=row.target_line_no,
                            status=row.status,
                            hunk_id=row.hunk_id,
                            spans=row.target_spans,
                            fold_region_id=fold_id,
                            is_fold_header=is_header,
                            folded_count=folded_cnt,
                        )
                    )
        finally:
            self.source_pane._suppress_change_signal = False
            self.target_pane._suppress_change_signal = False

    def _apply_fold_visibility(self) -> None:
        if self.diff_result is None:
            return

        hidden_rows: set[int] = set()
        for region in self.diff_result.fold_regions:
            if region.collapsed:
                # Keep row_start visible as the fold header badge; hide row_start+1 .. row_end-1
                for r_idx in range(region.row_start + 1, region.row_end):
                    hidden_rows.add(r_idx)

        for pane in (self.source_pane, self.target_pane):
            doc = pane.document()
            block = doc.begin()
            idx = 0
            while block.isValid():
                should_show = idx not in hidden_rows
                if block.isVisible() != should_show:
                    block.setVisible(should_show)
                block = block.next()
                idx += 1
            doc.markContentsDirty(0, max(1, doc.characterCount()))
            pane.refresh_highlights()
            pane.gutter.update()
            pane.viewport().update()

        self.bridge.update()

    def toggle_fold_region(self, fold_id: int) -> None:
        if self.diff_result is None:
            return
        for region in self.diff_result.fold_regions:
            if region.fold_id == fold_id:
                region.collapsed = not region.collapsed
                break
        self._apply_fold_visibility()

    def _schedule_live_rediff(self) -> None:
        if self.source_pane._suppress_change_signal:
            return
        self.set_dirty(True)
        self._live_diff_timer.start()

    def _on_live_source_edited(self) -> None:
        self.recompute_diff(preserve_scroll=True)

    # ------------------------------------------------------------------
    # Hunk Navigation & Scrolling
    # ------------------------------------------------------------------

    def _set_active_hunk(self, hunk_id: int, scroll: bool = False) -> None:
        if self.diff_result is None or not self.diff_result.hunks:
            return
        hunk_id = max(0, min(hunk_id, len(self.diff_result.hunks) - 1))
        self.active_hunk_id = hunk_id
        self.source_pane.active_hunk_id = hunk_id
        self.target_pane.active_hunk_id = hunk_id
        self.bridge.set_hunks(self.diff_result.hunks, hunk_id)
        self.active_hunk_changed.emit(hunk_id + 1, len(self.diff_result.hunks))

        if scroll:
            hunk = self.diff_result.hunks[hunk_id]
            self.scroll_to_row(hunk.row_start)

        self.source_pane.viewport().update()
        self.target_pane.viewport().update()

    def jump_to_hunk(self, hunk_id: int) -> None:
        self._set_active_hunk(hunk_id, scroll=True)

    def next_hunk(self) -> None:
        if self.diff_result is None or not self.diff_result.hunks:
            return
        total = len(self.diff_result.hunks)
        next_id = 0 if self.active_hunk_id is None else (self.active_hunk_id + 1) % total
        self._set_active_hunk(next_id, scroll=True)

    def previous_hunk(self) -> None:
        if self.diff_result is None or not self.diff_result.hunks:
            return
        total = len(self.diff_result.hunks)
        prev_id = (
            total - 1
            if self.active_hunk_id is None
            else (self.active_hunk_id - 1 + total) % total
        )
        self._set_active_hunk(prev_id, scroll=True)

    def scroll_to_row(self, row_index: int) -> None:
        doc = self.source_pane.document()
        if doc.blockCount() == 0:
            return
        clamped = max(0, min(row_index, doc.blockCount() - 1))
        block = doc.findBlockByNumber(clamped)
        if block.isValid():
            tc = QTextCursor(block)
            self.source_pane.setTextCursor(tc)
            self.source_pane.centerCursor()
            tgt_block = self.target_pane.document().findBlockByNumber(clamped)
            if tgt_block.isValid():
                self.target_pane.setTextCursor(QTextCursor(tgt_block))
                self.target_pane.centerCursor()
        self.bridge.update()
        self._update_overview_viewport()

    def _sync_from_source_vscroll(self, value: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            self.target_pane.verticalScrollBar().setValue(value)
            self.bridge.update()
            self._update_overview_viewport()
        finally:
            self._syncing_scroll = False

    def _sync_from_target_vscroll(self, value: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            self.source_pane.verticalScrollBar().setValue(value)
            self.bridge.update()
            self._update_overview_viewport()
        finally:
            self._syncing_scroll = False

    def _sync_from_source_hscroll(self, value: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            self.target_pane.horizontalScrollBar().setValue(value)
        finally:
            self._syncing_scroll = False

    def _sync_from_target_hscroll(self, value: int) -> None:
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            self.source_pane.horizontalScrollBar().setValue(value)
        finally:
            self._syncing_scroll = False

    def _update_overview_viewport(self) -> None:
        sb = self.source_pane.verticalScrollBar()
        maximum = sb.maximum()
        page_step = sb.pageStep()
        total_range = max(1, maximum + page_step)
        start_frac = sb.value() / total_range
        end_frac = (sb.value() + page_step) / total_range
        self.overview_bar.set_viewport_fraction(start_frac, end_frac)
