"""Perbandingan piksel antar-gambar menggunakan Pillow & NumPy dengan visualisasi diff overlay."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

from src.core.folder_sync import FolderScanner


@dataclass(slots=True)
class ImageDiffResult:
    """Hasil komprehensif perbandingan dua berkas gambar beserta citra overlay & heatmap."""

    left_image: Image.Image
    right_image: Image.Image
    diff_overlay_image: Image.Image
    heatmap_image: Image.Image
    left_size: tuple[int, int]
    right_size: tuple[int, int]
    canvas_size: tuple[int, int]
    total_pixels: int
    diff_pixels: int
    diff_percentage: float
    mean_abs_error: float
    psnr_db: float
    tolerance: int


class ImageDiffEngine:
    """Mesin perbandingan gambar piksel-demi-piksel berbasis NumPy dan Pillow."""

    @staticmethod
    def _load_rgba(path_ref: str) -> Image.Image:
        raw_bytes = FolderScanner.read_virtual_bytes(path_ref)
        with Image.open(io.BytesIO(raw_bytes)) as img:
            return img.convert("RGBA")

    @staticmethod
    def image_to_png_bytes(image: Image.Image) -> bytes:
        """Mengonversi objek PIL Image menjadi byte PNG untuk GUI atau ekspor laporan."""
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()

    def compare(
        self,
        left_ref: str,
        right_ref: str,
        tolerance: int = 0,
    ) -> ImageDiffResult:
        """Membandingkan dua gambar dan menghasilkan citra overlay selisih serta peta panas."""
        clamped_tol = max(0, min(255, int(tolerance)))
        left_img = self._load_rgba(left_ref)
        right_img = self._load_rgba(right_ref)

        l_w, l_h = left_img.size
        r_w, r_h = right_img.size
        canvas_w = max(l_w, r_w)
        canvas_h = max(l_h, r_h)

        # Tempatkan kedua gambar pada kanvas berdimensi seragam untuk analisis per-piksel
        left_canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        right_canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        left_canvas.paste(left_img, (0, 0))
        right_canvas.paste(right_img, (0, 0))

        arr_l = np.asarray(left_canvas, dtype=np.int16)
        arr_r = np.asarray(right_canvas, dtype=np.int16)

        abs_diff = np.abs(arr_l - arr_r)  # Shape: (H, W, 4)
        max_channel_diff = np.max(abs_diff, axis=2)  # Shape: (H, W)

        # Mask area di luar batas salah satu gambar jika resolusi berbeda
        in_left = np.zeros((canvas_h, canvas_w), dtype=bool)
        in_left[:l_h, :l_w] = True
        in_right = np.zeros((canvas_h, canvas_w), dtype=bool)
        in_right[:r_h, :r_w] = True
        size_mismatch_mask = in_left ^ in_right

        diff_mask = (max_channel_diff > clamped_tol) | size_mismatch_mask

        total_pixels = int(canvas_w * canvas_h)
        diff_pixels = int(np.count_nonzero(diff_mask))
        diff_percentage = (diff_pixels / total_pixels * 100.0) if total_pixels > 0 else 0.0

        mse = float(np.mean(np.square(abs_diff.astype(np.float64))))
        mean_abs_error = float(np.mean(abs_diff.astype(np.float64)))
        if mse <= 1e-12:
            psnr_db = float("inf")
        else:
            psnr_db = 20.0 * math.log10(255.0 / math.sqrt(mse))

        # Bangun Diff Overlay: piksel identik diredupkan grayscale, piksel berbeda disorot magenta terang
        gray_base = np.mean(arr_r[:, :, :3], axis=2).astype(np.uint8)
        overlay = np.zeros((canvas_h, canvas_w, 4), dtype=np.uint8)
        overlay[:, :, 0] = (gray_base * 0.45).astype(np.uint8)
        overlay[:, :, 1] = (gray_base * 0.45).astype(np.uint8)
        overlay[:, :, 2] = (gray_base * 0.50).astype(np.uint8)
        overlay[:, :, 3] = 220

        # Piksel berbeda di dalam irisan kedua gambar -> Merah/Magenta Vivid
        content_diff = diff_mask & (~size_mismatch_mask)
        overlay[content_diff] = np.array([255, 42, 95, 245], dtype=np.uint8)

        # Piksel di luar batas dimensi gambar yang lebih kecil -> Amber/Kuning
        overlay[size_mismatch_mask] = np.array([255, 184, 0, 235], dtype=np.uint8)

        diff_overlay_image = Image.fromarray(overlay, mode="RGBA")

        # Bangun Heatmap RGB berdasarkan intensitas perbedaan kanal
        norm_diff = np.clip(max_channel_diff.astype(np.float32) / 255.0, 0.0, 1.0)
        heatmap = np.zeros((canvas_h, canvas_w, 3), dtype=np.uint8)
        heatmap[:, :, 0] = np.clip(norm_diff * 2.0 * 255.0, 0, 255).astype(np.uint8)
        heatmap[:, :, 1] = np.clip((1.0 - np.abs(norm_diff - 0.5) * 2.0) * 220.0, 0, 255).astype(np.uint8)
        heatmap[:, :, 2] = np.where(diff_mask, 40, 24).astype(np.uint8)
        heatmap_image = Image.fromarray(heatmap, mode="RGB")

        return ImageDiffResult(
            left_image=left_img,
            right_image=right_img,
            diff_overlay_image=diff_overlay_image,
            heatmap_image=heatmap_image,
            left_size=(l_w, l_h),
            right_size=(r_w, r_h),
            canvas_size=(canvas_w, canvas_h),
            total_pixels=total_pixels,
            diff_pixels=diff_pixels,
            diff_percentage=diff_percentage,
            mean_abs_error=mean_abs_error,
            psnr_db=psnr_db,
            tolerance=clamped_tol,
        )