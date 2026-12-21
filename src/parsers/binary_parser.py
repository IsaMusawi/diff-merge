"""Pembacaan byte-level dan perbandingan hex dump untuk file terkompilasi/biner."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from src.core.folder_sync import FolderScanner


@dataclass(slots=True)
class HexRow:
    """Satu baris tampilan Hex Dump (16 byte per baris) beserta masker perbedaan."""

    offset: int
    left_bytes: bytes
    right_bytes: bytes
    diff_mask: list[bool]
    left_hex: str
    right_hex: str
    left_ascii: str
    right_ascii: str

    @property
    def has_diff(self) -> bool:
        return any(self.diff_mask)


@dataclass(slots=True)
class BinaryDiffResult:
    """Hasil perbandingan biner byte-level beserta metadata hash dan statistik."""

    left_size: int
    right_size: int
    inspected_bytes: int
    diff_byte_count: int
    identical_byte_count: int
    first_diff_offset: int | None
    sha256_left: str
    sha256_right: str
    is_truncated: bool
    rows: list[HexRow]


class BinaryDiffEngine:
    """Mesin pembanding biner 16-byte aligned untuk tampilan Hex Dump berdampingan."""

    BYTES_PER_ROW = 16
    DEFAULT_MAX_INSPECT_BYTES = 2 * 1024 * 1024  # 2 MiB agar rendering GUI tetap responsif

    @staticmethod
    def _format_hex_line(chunk: bytes) -> str:
        cells = [f"{b:02X}" for b in chunk]
        while len(cells) < 16:
            cells.append("  ")
        left_half = " ".join(cells[:8])
        right_half = " ".join(cells[8:])
        return f"{left_half}  {right_half}"

    @staticmethod
    def _format_ascii_line(chunk: bytes) -> str:
        chars = [chr(b) if 32 <= b <= 126 else "." for b in chunk]
        return "".join(chars).ljust(16)

    def compare(
        self,
        left_ref: str,
        right_ref: str,
        max_inspect_bytes: int = DEFAULT_MAX_INSPECT_BYTES,
    ) -> BinaryDiffResult:
        """Membandingkan dua berkas biner dan menyusun baris-baris HexRow."""
        left_raw = FolderScanner.read_virtual_bytes(left_ref)
        right_raw = FolderScanner.read_virtual_bytes(right_ref)

        sha256_left = hashlib.sha256(left_raw).hexdigest()
        sha256_right = hashlib.sha256(right_raw).hexdigest()

        left_size = len(left_raw)
        right_size = len(right_raw)
        full_max_len = max(left_size, right_size)

        # Hitung total perbedaan byte pada seluruh panjang berkas
        min_full = min(left_size, right_size)
        diff_byte_count = abs(left_size - right_size)
        identical_byte_count = 0
        first_diff_offset: int | None = None

        for idx in range(min_full):
            if left_raw[idx] != right_raw[idx]:
                diff_byte_count += 1
                if first_diff_offset is None:
                    first_diff_offset = idx
            else:
                identical_byte_count += 1

        if first_diff_offset is None and left_size != right_size:
            first_diff_offset = min_full

        inspect_len = min(full_max_len, max_inspect_bytes)
        is_truncated = full_max_len > max_inspect_bytes

        rows: list[HexRow] = []
        for offset in range(0, inspect_len, self.BYTES_PER_ROW):
            l_chunk = left_raw[offset : offset + self.BYTES_PER_ROW]
            r_chunk = right_raw[offset : offset + self.BYTES_PER_ROW]

            diff_mask: list[bool] = []
            for col in range(self.BYTES_PER_ROW):
                has_l = col < len(l_chunk)
                has_r = col < len(r_chunk)
                if not has_l and not has_r:
                    diff_mask.append(False)
                elif has_l != has_r:
                    diff_mask.append(True)
                else:
                    diff_mask.append(l_chunk[col] != r_chunk[col])

            rows.append(
                HexRow(
                    offset=offset,
                    left_bytes=l_chunk,
                    right_bytes=r_chunk,
                    diff_mask=diff_mask,
                    left_hex=self._format_hex_line(l_chunk),
                    right_hex=self._format_hex_line(r_chunk),
                    left_ascii=self._format_ascii_line(l_chunk),
                    right_ascii=self._format_ascii_line(r_chunk),
                )
            )

        return BinaryDiffResult(
            left_size=left_size,
            right_size=right_size,
            inspected_bytes=inspect_len,
            diff_byte_count=diff_byte_count,
            identical_byte_count=identical_byte_count,
            first_diff_offset=first_diff_offset,
            sha256_left=sha256_left,
            sha256_right=sha256_right,
            is_truncated=is_truncated,
            rows=rows,
        )