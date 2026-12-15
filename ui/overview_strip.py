"""Strip peta ikhtisar di sepanjang vertical scrollbar dengan penanda warna dan click-to-jump."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PyQt6.QtWidgets import QWidget


class OverviewStrip(QWidget):
    """Peta mini vertikal yang memvisualisasikan distribusi perubahan di seluruh dokumen."""

    jumpRequested = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Overview Map — Klik atau seret untuk melompat ke lokasi perubahan")

        self._markers: list[tuple[float, float, str]] = []
        self._viewport_top: float = 0.0
        self._viewport_bottom: float = 1.0
        self._is_dark: bool = True
        self._dragging: bool = False

    def set_theme(self, is_dark: bool) -> None:
        """Memperbarui palet warna sesuai tema aplikasi."""
        self._is_dark = is_dark
        self.update()

    def set_markers(self, markers: list[tuple[float, float, str]]) -> None:
        """Mengatur daftar penanda perubahan: (start_ratio, end_ratio, category)."""
        self._markers = markers
        self.update()

    def set_viewport(self, top_ratio: float, bottom_ratio: float) -> None:
        """Memperbarui indikator posisi viewport aktif pada peta ikhtisar."""
        self._viewport_top = max(0.0, min(1.0, top_ratio))
        self._viewport_bottom = max(self._viewport_top, min(1.0, bottom_ratio))
        self.update()

    def _color_for_category(self, category: str) -> QColor:
        if category == "delete":
            return QColor("#f43f5e")  # Merah / Merah Muda (Removed)
        if category == "insert":
            return QColor("#10b981")  # Hijau (Inserted)
        if category == "conflict":
            return QColor("#ef4444")  # Merah peringatan konflik
        return QColor("#6366f1")      # Biru / Ungu (Changed)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        rect = self.rect()
        bg_color = QColor("#161b24") if self._is_dark else QColor("#eef2f6")
        border_color = QColor("#2a3241") if self._is_dark else QColor("#cbd5e1")
        painter.fillRect(rect, bg_color)

        painter.setPen(QPen(border_color, 1))
        painter.drawLine(0, 0, 0, rect.height())

        h = max(1, rect.height())
        w = rect.width()

        # Gambar penanda perubahan
        for start_r, end_r, category in self._markers:
            y1 = int(start_r * h)
            y2 = int(end_r * h)
            bar_h = max(3, y2 - y1)
            color = self._color_for_category(category)
            painter.fillRect(3, y1, w - 6, bar_h, color)

        # Gambar bingkai viewport aktif
        vp_y1 = self._viewport_top * h
        vp_y2 = max(vp_y1 + 10.0, self._viewport_bottom * h)
        vp_rect = QRectF(1.0, vp_y1, float(w - 2), min(float(h) - vp_y1, vp_y2 - vp_y1))
        vp_fill = QColor(255, 255, 255, 28) if self._is_dark else QColor(15, 23, 42, 24)
        vp_stroke = QColor(148, 163, 184, 150) if self._is_dark else QColor(71, 85, 105, 160)
        painter.fillRect(vp_rect, vp_fill)
        painter.setPen(QPen(vp_stroke, 1))
        painter.drawRect(vp_rect)

    def _emit_jump_for_y(self, y_pos: float) -> None:
        h = max(1, self.height())
        ratio = max(0.0, min(1.0, y_pos / float(h)))
        self.jumpRequested.emit(ratio)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._emit_jump_for_y(event.position().y())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._emit_jump_for_y(event.position().y())
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()