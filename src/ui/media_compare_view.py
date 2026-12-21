"""Tampilan khusus mode Image Comparison (pixel diff overlay/heatmap) dan Binary Hex Comparison."""

from __future__ import annotations

import math
from typing import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.parsers.binary_parser import BinaryDiffEngine, BinaryDiffResult
from src.parsers.image_parser import ImageDiffEngine, ImageDiffResult


class _WorkerSignals(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


class _AsyncMediaTask(QRunnable):
    """Tugas latar belakang QThreadPool untuk pemrosesan piksel gambar dan hex dump biner."""

    def __init__(self, fn: Callable[[], object]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = _WorkerSignals()

    def run(self) -> None:
        try:
            res = self._fn()
            self.signals.finished.emit(res)
        except Exception as exc:  # noqa: BLE001
            self.signals.failed.emit(str(exc))


class ImageZoomPane(QScrollArea):
    """Panel penampil gambar dengan dukungan skala zoom dan judul metadata."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        container = QWidget(self)
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(6, 6, 6, 6)
        vbox.setSpacing(6)

        self.lbl_title = QLabel(title, container)
        self.lbl_title.setObjectName("PaneHeaderLabel")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(self.lbl_title)

        self.lbl_canvas = QLabel("Tidak ada gambar", container)
        self.lbl_canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(self.lbl_canvas, 1)

        self.setWidget(container)
        self._raw_pixmap: QPixmap | None = None
        self._zoom_factor: float = 1.0

    def set_title(self, title: str) -> None:
        self.lbl_title.setText(title)

    def set_pixmap(self, pixmap: QPixmap, zoom_factor: float) -> None:
        self._raw_pixmap = pixmap
        self._zoom_factor = zoom_factor
        self._render_scaled()

    def set_zoom(self, zoom_factor: float) -> None:
        self._zoom_factor = zoom_factor
        self._render_scaled()

    def _render_scaled(self) -> None:
        if self._raw_pixmap is None or self._raw_pixmap.isNull():
            return
        if self._zoom_factor <= 0.0:
            avail_w = max(120, self.viewport().width() - 24)
            avail_h = max(120, self.viewport().height() - 46)
            scaled = self._raw_pixmap.scaled(
                avail_w,
                avail_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_canvas.setPixmap(scaled)
        else:
            target_w = max(1, int(self._raw_pixmap.width() * self._zoom_factor))
            target_h = max(1, int(self._raw_pixmap.height() * self._zoom_factor))
            scaled = self._raw_pixmap.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self.lbl_canvas.setPixmap(scaled)


class MediaCompareView(QWidget):
    """Widget terpadu untuk perbandingan gambar piksel-demi-piksel dan inspeksi hex biner."""

    statusMessageChanged = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_dark = True
        self._thread_pool = QThreadPool.globalInstance()
        self._image_engine = ImageDiffEngine()
        self._binary_engine = BinaryDiffEngine()

        self._left_ref: str | None = None
        self._right_ref: str | None = None
        self._current_image_result: ImageDiffResult | None = None
        self._current_binary_result: BinaryDiffResult | None = None
        self._diff_row_indices: list[int] = []
        self._current_diff_cursor: int = -1

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        # Halaman 0: Image Comparison View
        self.image_page = QWidget(self)
        img_layout = QVBoxLayout(self.image_page)
        img_layout.setContentsMargins(6, 6, 6, 6)
        img_layout.setSpacing(6)

        img_toolbar = QHBoxLayout()
        img_toolbar.setSpacing(10)

        img_toolbar.addWidget(QLabel("Mode Visualisasi:"))
        self.cmb_overlay_mode = QComboBox(self)
        self.cmb_overlay_mode.addItems(["Diff Overlay (Magenta/Amber)", "Difference Heatmap"])
        self.cmb_overlay_mode.currentIndexChanged.connect(self._refresh_center_image)
        img_toolbar.addWidget(self.cmb_overlay_mode)

        img_toolbar.addWidget(QLabel("Toleransi Piksel (0-100):"))
        self.sld_tolerance = QSlider(Qt.Orientation.Horizontal, self)
        self.sld_tolerance.setRange(0, 100)
        self.sld_tolerance.setValue(0)
        self.sld_tolerance.setFixedWidth(140)
        self.sld_tolerance.sliderReleased.connect(self._recompute_image_diff)
        img_toolbar.addWidget(self.sld_tolerance)

        self.lbl_tolerance_val = QLabel("0")
        self.sld_tolerance.valueChanged.connect(lambda v: self.lbl_tolerance_val.setText(str(v)))
        img_toolbar.addWidget(self.lbl_tolerance_val)

        img_toolbar.addWidget(QLabel("Zoom:"))
        self.cmb_zoom = QComboBox(self)
        self.cmb_zoom.addItems(["Fit to Window", "50%", "100%", "200%", "400%"])
        self.cmb_zoom.currentIndexChanged.connect(self._apply_zoom_selection)
        img_toolbar.addWidget(self.cmb_zoom)

        img_toolbar.addStretch(1)
        self.lbl_image_metrics = QLabel("Siap membandingkan gambar")
        self.lbl_image_metrics.setObjectName("StatsBadgeLabel")
        img_toolbar.addWidget(self.lbl_image_metrics)

        img_layout.addLayout(img_toolbar)

        img_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.pane_img_left = ImageZoomPane("Left Image (Source)", self)
        self.pane_img_center = ImageZoomPane("Pixel Diff Overlay", self)
        self.pane_img_right = ImageZoomPane("Right Image (Target)", self)
        img_splitter.addWidget(self.pane_img_left)
        img_splitter.addWidget(self.pane_img_center)
        img_splitter.addWidget(self.pane_img_right)
        img_splitter.setSizes([360, 420, 360])
        img_layout.addWidget(img_splitter, 1)

        self.stack.addWidget(self.image_page)

        # Halaman 1: Binary Hex Comparison View
        self.binary_page = QWidget(self)
        bin_layout = QVBoxLayout(self.binary_page)
        bin_layout.setContentsMargins(6, 6, 6, 6)
        bin_layout.setSpacing(6)

        bin_toolbar = QHBoxLayout()
        bin_toolbar.setSpacing(10)

        self.btn_prev_hex_diff = QPushButton("↑ Previous Diff Offset", self)
        self.btn_prev_hex_diff.clicked.connect(self.navigate_prev_diff)
        bin_toolbar.addWidget(self.btn_prev_hex_diff)

        self.btn_next_hex_diff = QPushButton("↓ Next Diff Offset", self)
        self.btn_next_hex_diff.clicked.connect(self.navigate_next_diff)
        bin_toolbar.addWidget(self.btn_next_hex_diff)

        bin_toolbar.addStretch(1)
        self.lbl_binary_metrics = QLabel("Siap membandingkan berkas biner")
        self.lbl_binary_metrics.setObjectName("StatsBadgeLabel")
        bin_toolbar.addWidget(self.lbl_binary_metrics)

        bin_layout.addLayout(bin_toolbar)

        self.hex_table = QTableWidget(0, 5, self)
        self.hex_table.setHorizontalHeaderLabels(
            [
                "Offset (Hex)",
                "Left Hex (16 Bytes)",
                "Left ASCII",
                "Right Hex (16 Bytes)",
                "Right ASCII",
            ]
        )
        self.hex_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hex_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hex_table.verticalHeader().setVisible(False)
        mono_font = QFont("Consolas", 10)
        mono_font.setStyleHint(QFont.StyleHint.Monospace)
        self.hex_table.setFont(mono_font)

        header = self.hex_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

        bin_layout.addWidget(self.hex_table, 1)
        self.stack.addWidget(self.binary_page)

    def set_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        if self._current_binary_result is not None:
            self._populate_hex_table(self._current_binary_result)

    @staticmethod
    def _pil_to_pixmap(pil_image: object) -> QPixmap:
        png_bytes = ImageDiffEngine.image_to_png_bytes(pil_image)  # type: ignore[arg-type]
        qimg = QImage.fromData(png_bytes, "PNG")
        return QPixmap.fromImage(qimg)

    def _current_zoom_value(self) -> float:
        text = self.cmb_zoom.currentText()
        if text == "Fit to Window":
            return 0.0
        return float(text.rstrip("%")) / 100.0

    def _apply_zoom_selection(self) -> None:
        z = self._current_zoom_value()
        self.pane_img_left.set_zoom(z)
        self.pane_img_center.set_zoom(z)
        self.pane_img_right.set_zoom(z)

    def load_images(self, left_ref: str, right_ref: str, left_label: str = "Left", right_label: str = "Right") -> None:
        """Memuat dan membandingkan dua berkas gambar secara asinkron."""
        self.stack.setCurrentWidget(self.image_page)
        self._left_ref = left_ref
        self._right_ref = right_ref
        self.pane_img_left.set_title(left_label)
        self.pane_img_right.set_title(right_label)
        self._recompute_image_diff()

    def _recompute_image_diff(self) -> None:
        if not self._left_ref or not self._right_ref:
            return
        tol = self.sld_tolerance.value()
        l_ref = self._left_ref
        r_ref = self._right_ref
        self.statusMessageChanged.emit("Menghitung perbedaan piksel gambar...")

        task = _AsyncMediaTask(lambda: self._image_engine.compare(l_ref, r_ref, tolerance=tol))
        task.signals.finished.connect(self._on_image_diff_ready)
        task.signals.failed.connect(lambda err: self.statusMessageChanged.emit(f"Gagal membandingkan gambar: {err}"))
        self._thread_pool.start(task)

    def _on_image_diff_ready(self, result_obj: object) -> None:
        if not isinstance(result_obj, ImageDiffResult):
            return
        self._current_image_result = result_obj
        z = self._current_zoom_value()

        self.pane_img_left.set_pixmap(self._pil_to_pixmap(result_obj.left_image), z)
        self.pane_img_right.set_pixmap(self._pil_to_pixmap(result_obj.right_image), z)
        self._refresh_center_image()

        psnr_str = "∞ (Identical)" if math.isinf(result_obj.psnr_db) else f"{result_obj.psnr_db:.2f} dB"
        summary = (
            f"Left: {result_obj.left_size[0]}×{result_obj.left_size[1]} | "
            f"Right: {result_obj.right_size[0]}×{result_obj.right_size[1]} | "
            f"Diff Pixels: {result_obj.diff_pixels:,} ({result_obj.diff_percentage:.2f}%) | "
            f"MAE: {result_obj.mean_abs_error:.2f} | PSNR: {psnr_str}"
        )
        self.lbl_image_metrics.setText(summary)
        self.statusMessageChanged.emit(summary)

    def _refresh_center_image(self) -> None:
        if self._current_image_result is None:
            return
        z = self._current_zoom_value()
        if self.cmb_overlay_mode.currentIndex() == 0:
            self.pane_img_center.set_title("Pixel Diff Overlay (Magenta = Changed, Amber = Size Mismatch)")
            self.pane_img_center.set_pixmap(self._pil_to_pixmap(self._current_image_result.diff_overlay_image), z)
        else:
            self.pane_img_center.set_title("Difference Intensity Heatmap")
            self.pane_img_center.set_pixmap(self._pil_to_pixmap(self._current_image_result.heatmap_image), z)

    def load_binaries(self, left_ref: str, right_ref: str) -> None:
        """Memuat dan membandingkan dua berkas biner secara asinkron."""
        self.stack.setCurrentWidget(self.binary_page)
        self._left_ref = left_ref
        self._right_ref = right_ref
        self.statusMessageChanged.emit("Membaca hex dump biner...")

        task = _AsyncMediaTask(lambda: self._binary_engine.compare(left_ref, right_ref))
        task.signals.finished.connect(self._on_binary_diff_ready)
        task.signals.failed.connect(lambda err: self.statusMessageChanged.emit(f"Gagal membaca biner: {err}"))
        self._thread_pool.start(task)

    def _on_binary_diff_ready(self, result_obj: object) -> None:
        if not isinstance(result_obj, BinaryDiffResult):
            return
        self._current_binary_result = result_obj
        self._populate_hex_table(result_obj)

        first_off = (
            f"0x{result_obj.first_diff_offset:08X}" if result_obj.first_diff_offset is not None else "None"
        )
        trunc_note = " [Preview 2 MiB]" if result_obj.is_truncated else ""
        summary = (
            f"Left: {result_obj.left_size:,} B | Right: {result_obj.right_size:,} B | "
            f"Diff Bytes: {result_obj.diff_byte_count:,} | First Diff: {first_off}{trunc_note}"
        )
        self.lbl_binary_metrics.setText(summary)
        self.statusMessageChanged.emit(summary)

    def _populate_hex_table(self, result: BinaryDiffResult) -> None:
        self.hex_table.setUpdatesEnabled(False)
        try:
            self.hex_table.setRowCount(len(result.rows))
            self._diff_row_indices.clear()
            self._current_diff_cursor = -1

            diff_bg = QColor(99, 102, 241, 68) if self._is_dark else QColor(199, 210, 254, 195)
            diff_fg = QColor("#f87171") if self._is_dark else QColor("#b91c1c")

            for row_idx, row in enumerate(result.rows):
                items = [
                    QTableWidgetItem(f"0x{row.offset:08X}"),
                    QTableWidgetItem(row.left_hex),
                    QTableWidgetItem(row.left_ascii),
                    QTableWidgetItem(row.right_hex),
                    QTableWidgetItem(row.right_ascii),
                ]
                if row.has_diff:
                    self._diff_row_indices.append(row_idx)
                    for col_idx, it in enumerate(items):
                        it.setBackground(diff_bg)
                        if col_idx in (1, 3):
                            it.setForeground(diff_fg)

                for col_idx, it in enumerate(items):
                    self.hex_table.setItem(row_idx, col_idx, it)
        finally:
            self.hex_table.setUpdatesEnabled(True)

    def navigate_next_diff(self) -> bool:
        if not self._diff_row_indices:
            return False
        self._current_diff_cursor = (self._current_diff_cursor + 1) % len(self._diff_row_indices)
        target_row = self._diff_row_indices[self._current_diff_cursor]
        self.hex_table.selectRow(target_row)
        self.hex_table.scrollToItem(self.hex_table.item(target_row, 0))
        return True

    def navigate_prev_diff(self) -> bool:
        if not self._diff_row_indices:
            return False
        self._current_diff_cursor = (self._current_diff_cursor - 1) % len(self._diff_row_indices)
        target_row = self._diff_row_indices[self._current_diff_cursor]
        self.hex_table.selectRow(target_row)
        self.hex_table.scrollToItem(self.hex_table.item(target_row, 0))
        return True