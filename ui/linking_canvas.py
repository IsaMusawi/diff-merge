"""Kanvas QPainter penghubung blok perubahan dengan kurva Bezier dan tombol aksi cepat saat hover."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PyQt6.QtWidgets import QWidget


@dataclass(slots=True)
class HunkVisualConnection:
    """Geometri vertikal layar untuk menghubungkan satu blok perubahan di antara dua panel."""

    hunk_id: int
    category: str  # 'delete', 'insert', 'replace', 'conflict'
    left_top_y: float
    left_bottom_y: float
    right_top_y: float
    right_bottom_y: float
    left_is_void: bool = False
    right_is_void: bool = False
    can_copy_left_to_right: bool = True
    can_copy_right_to_left: bool = True
    is_conflict: bool = False


class LinkingCanvas(QWidget):
    """Widget tengah berbasis QPainter yang merender kurva Bezier dan tombol copy/merge saat hover."""

    copyHunkRequested = pyqtSignal(int, str)  # (hunk_id, 'left_to_right' | 'right_to_left')

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(54)
        self.setMouseTracking(True)

        self._connections: list[HunkVisualConnection] = []
        self._sync_segments: list[tuple[float, float]] = []
        self._hovered_hunk_id: int | None = None
        self._hovered_btn: str | None = None  # 'left_to_right' | 'right_to_left'
        self._is_dark: bool = True

        self._cached_paths: dict[int, QPainterPath] = {}
        self._btn_rects: dict[tuple[int, str], QRectF] = {}

    def set_theme(self, is_dark: bool) -> None:
        """Memperbarui warna latar dan garis sesuai tema Dark/Light."""
        self._is_dark = is_dark
        self.update()

    def set_connections(
        self,
        connections: list[HunkVisualConnection],
        sync_segments: list[tuple[float, float]] | None = None,
    ) -> None:
        """Memperbarui koordinat kurva Bezier dan garis Synchronization Links."""
        self._connections = connections
        self._sync_segments = sync_segments or []
        self.update()

    def _palette_for_category(self, category: str, hovered: bool) -> tuple[QColor, QColor]:
        alpha_fill = 95 if hovered else 56
        alpha_stroke = 235 if hovered else 175

        if category == "delete":
            return QColor(244, 63, 94, alpha_fill), QColor(244, 63, 94, alpha_stroke)
        if category == "insert":
            return QColor(16, 185, 129, alpha_fill), QColor(16, 185, 129, alpha_stroke)
        if category == "conflict":
            return QColor(239, 68, 68, 120 if hovered else 80), QColor(239, 68, 68, 245)
        return QColor(99, 102, 241, alpha_fill), QColor(129, 140, 248, alpha_stroke)

    def _build_bezier_ribbon(self, conn: HunkVisualConnection, width: float) -> QPainterPath:
        """Membangun pita Bezier yang meruncing ke titik sisip pada sisi void alignment gap."""
        l_top = conn.left_top_y
        l_bot = l_top if conn.left_is_void else max(l_top, conn.left_bottom_y)
        r_top = conn.right_top_y
        r_bot = r_top if conn.right_is_void else max(r_top, conn.right_bottom_y)

        ctrl_x1 = width * 0.42
        ctrl_x2 = width * 0.58

        path = QPainterPath()
        path.moveTo(0.0, l_top)
        path.cubicTo(
            QPointF(ctrl_x1, l_top),
            QPointF(ctrl_x2, r_top),
            QPointF(width, r_top),
        )
        path.lineTo(width, r_bot)
        path.cubicTo(
            QPointF(ctrl_x2, r_bot),
            QPointF(ctrl_x1, l_bot),
            QPointF(0.0, l_bot),
        )
        path.closeSubpath()
        return path

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())

        bg = QColor("#181d27") if self._is_dark else QColor("#f4f6f9")
        border = QColor("#2a3241") if self._is_dark else QColor("#cbd5e1")
        painter.fillRect(rect, bg)

        painter.setPen(QPen(border, 1))
        painter.drawLine(0, 0, 0, int(h))
        painter.drawLine(int(w) - 1, 0, int(w) - 1, int(h))

        self._cached_paths.clear()
        self._btn_rects.clear()

        for conn in self._connections:
            if max(conn.left_bottom_y, conn.right_bottom_y) < -20.0:
                continue
            if min(conn.left_top_y, conn.right_top_y) > h + 20.0:
                continue

            is_hovered = conn.hunk_id == self._hovered_hunk_id
            ribbon_path = self._build_bezier_ribbon(conn, w)
            self._cached_paths[conn.hunk_id] = ribbon_path

            fill_color, stroke_color = self._palette_for_category(conn.category, is_hovered)
            painter.fillPath(ribbon_path, QBrush(fill_color))
            painter.setPen(QPen(stroke_color, 1.5 if is_hovered else 1.1))
            painter.drawPath(ribbon_path)

            mid_y = (conn.left_top_y + conn.left_bottom_y) * 0.5
            mid_y = max(14.0, min(h - 14.0, mid_y))

            if conn.is_conflict and not is_hovered:
                badge_rect = QRectF(w * 0.5 - 9.0, mid_y - 9.0, 18.0, 18.0)
                painter.setBrush(QBrush(QColor("#dc2626")))
                painter.setPen(QPen(QColor("#ffffff"), 1.2))
                painter.drawEllipse(badge_rect)
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, "!")

            if is_hovered:
                btn_size = 20.0
                if conn.can_copy_left_to_right:
                    r_l2r = QRectF(4.0, mid_y - btn_size * 0.5, btn_size, btn_size)
                    self._btn_rects[(conn.hunk_id, "left_to_right")] = r_l2r
                    active_l2r = self._hovered_btn == "left_to_right"
                    painter.setBrush(QBrush(QColor("#2563eb" if active_l2r else "#1e293b")))
                    painter.setPen(QPen(QColor("#93c5fd"), 1.2))
                    painter.drawRoundedRect(r_l2r, 5.0, 5.0)
                    painter.setPen(QColor("#ffffff"))
                    painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                    painter.drawText(r_l2r, Qt.AlignmentFlag.AlignCenter, "→")

                if conn.can_copy_right_to_left:
                    r_r2l = QRectF(w - btn_size - 4.0, mid_y - btn_size * 0.5, btn_size, btn_size)
                    self._btn_rects[(conn.hunk_id, "right_to_left")] = r_r2l
                    active_r2l = self._hovered_btn == "right_to_left"
                    painter.setBrush(QBrush(QColor("#059669" if active_r2l else "#1e293b")))
                    painter.setPen(QPen(QColor("#6ee7b7"), 1.2))
                    painter.drawRoundedRect(r_r2l, 5.0, 5.0)
                    painter.setPen(QColor("#ffffff"))
                    painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                    painter.drawText(r_r2l, Qt.AlignmentFlag.AlignCenter, "←")

        if self._sync_segments:
            sync_pen = QPen(QColor("#f59e0b"), 1.6, Qt.PenStyle.DashLine)
            painter.setPen(sync_pen)
            for left_y, right_y in self._sync_segments:
                sync_path = QPainterPath()
                sync_path.moveTo(0.0, left_y)
                sync_path.cubicTo(
                    QPointF(w * 0.4, left_y),
                    QPointF(w * 0.6, right_y),
                    QPointF(w, right_y),
                )
                painter.drawPath(sync_path)
                painter.setBrush(QBrush(QColor("#f59e0b")))
                painter.drawEllipse(QPointF(3.0, left_y), 3.0, 3.0)
                painter.drawEllipse(QPointF(w - 3.0, right_y), 3.0, 3.0)

    def _hit_test(self, pos: QPointF) -> tuple[int | None, str | None]:
        for (hunk_id, direction), rect in self._btn_rects.items():
            if rect.adjusted(-2.0, -2.0, 2.0, 2.0).contains(pos):
                return hunk_id, direction

        for hunk_id, path in self._cached_paths.items():
            bounds = path.boundingRect().adjusted(-4.0, -8.0, 4.0, 8.0)
            if path.contains(pos) or bounds.contains(pos):
                return hunk_id, None

        return None, None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hunk_id, btn_dir = self._hit_test(event.position())
        if hunk_id != self._hovered_hunk_id or btn_dir != self._hovered_btn:
            self._hovered_hunk_id = hunk_id
            self._hovered_btn = btn_dir
            if btn_dir is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                tip = (
                    "Salin blok perubahan ini ke panel kanan (→)"
                    if btn_dir == "left_to_right"
                    else "Salin blok perubahan ini ke panel kiri (←)"
                )
                self.setToolTip(tip)
            elif hunk_id is not None:
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.setToolTip("Klik tombol panah untuk menyalin/menggabungkan blok perubahan")
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.setToolTip("")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: object) -> None:
        if self._hovered_hunk_id is not None or self._hovered_btn is not None:
            self._hovered_hunk_id = None
            self._hovered_btn = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hunk_id, btn_dir = self._hit_test(event.position())
            if hunk_id is not None and btn_dir is not None:
                self.copyHunkRequested.emit(hunk_id, btn_dir)
                event.accept()
                return
        super().mousePressEvent(event)