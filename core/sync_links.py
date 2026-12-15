"""Manajemen Synchronization Links (titik jangkar manual untuk penyelarasan baris)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(slots=True)
class SyncLink:
    """Titik jangkar manual antara nomor baris panel kiri dan panel kanan (serta tengah untuk 3-way)."""

    link_id: str
    left_line: int
    right_line: int
    center_line: int | None = None
    label: str = ""


class SyncLinkManager:
    """Mengelola daftar titik jangkar terurut dan mempartisi rentang baris untuk DiffEngine."""

    def __init__(self) -> None:
        self._links: list[SyncLink] = []

    def add_link(
        self,
        left_line: int,
        right_line: int,
        center_line: int | None = None,
        label: str = "",
    ) -> SyncLink:
        """Menambahkan titik jangkar manual baru dengan validasi urutan agar tidak saling menyilang."""
        if left_line < 0 or right_line < 0 or (center_line is not None and center_line < 0):
            raise ValueError("Nomor baris Synchronization Link tidak boleh negatif.")

        # Gantikan link yang memiliki baris kiri atau kanan yang persis sama
        self._links = [
            lnk
            for lnk in self._links
            if lnk.left_line != left_line and lnk.right_line != right_line
        ]

        # Validasi agar garis jangkar tidak saling menyilang (monotonicity invariant)
        for existing in self._links:
            if (left_line < existing.left_line and right_line > existing.right_line) or (
                left_line > existing.left_line and right_line < existing.right_line
            ):
                raise ValueError(
                    f"Titik jangkar ({left_line + 1} ↔ {right_line + 1}) menyilang dengan "
                    f"jangkar yang sudah ada ({existing.left_line + 1} ↔ {existing.right_line + 1})."
                )

        new_link = SyncLink(
            link_id=uuid.uuid4().hex[:10],
            left_line=left_line,
            right_line=right_line,
            center_line=center_line,
            label=label or f"Anchor L{left_line + 1} ↔ R{right_line + 1}",
        )
        self._links.append(new_link)
        self._links.sort(key=lambda item: item.left_line)
        return new_link

    def remove_link(self, link_id: str) -> bool:
        """Menghapus titik jangkar berdasarkan ID."""
        before = len(self._links)
        self._links = [lnk for lnk in self._links if lnk.link_id != link_id]
        return len(self._links) < before

    def remove_link_at(self, side: str, line: int) -> bool:
        """Menghapus titik jangkar pada sisi ('left', 'right', 'center') dan baris tertentu."""
        before = len(self._links)
        if side == "left":
            self._links = [lnk for lnk in self._links if lnk.left_line != line]
        elif side == "right":
            self._links = [lnk for lnk in self._links if lnk.right_line != line]
        elif side == "center":
            self._links = [lnk for lnk in self._links if lnk.center_line != line]
        return len(self._links) < before

    def clear(self) -> None:
        """Menghapus seluruh titik jangkar manual."""
        self._links.clear()

    def get_links(self) -> list[SyncLink]:
        """Mengembalikan salinan daftar titik jangkar terurut."""
        return list(self._links)

    def adjust_links_on_edit(self, side: str, start_line: int, line_delta: int) -> None:
        """Menyesuaikan posisi baris jangkar secara otomatis saat pengguna mengedit teks."""
        if line_delta == 0:
            return
        updated: list[SyncLink] = []
        for lnk in self._links:
            if side == "left" and lnk.left_line >= start_line:
                lnk.left_line = max(0, lnk.left_line + line_delta)
            elif side == "right" and lnk.right_line >= start_line:
                lnk.right_line = max(0, lnk.right_line + line_delta)
            elif side == "center" and lnk.center_line is not None and lnk.center_line >= start_line:
                lnk.center_line = max(0, lnk.center_line + line_delta)
            updated.append(lnk)
        self._links = updated

    def partition_two_way(
        self,
        left_count: int,
        right_count: int,
    ) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        """Memecah rentang indeks baris kiri & kanan menjadi segmen-segmen berjangkar."""
        valid_links = [
            lnk
            for lnk in self._links
            if 0 <= lnk.left_line < left_count and 0 <= lnk.right_line < right_count
        ]
        if not valid_links:
            return [((0, left_count), (0, right_count))]

        segments: list[tuple[tuple[int, int], tuple[int, int]]] = []
        prev_l = 0
        prev_r = 0

        for lnk in valid_links:
            if lnk.left_line > prev_l or lnk.right_line > prev_r:
                segments.append(((prev_l, lnk.left_line), (prev_r, lnk.right_line)))
            # Baris jangkar itu sendiri disejajarkan sebagai 1-ke-1
            segments.append(((lnk.left_line, lnk.left_line + 1), (lnk.right_line, lnk.right_line + 1)))
            prev_l = lnk.left_line + 1
            prev_r = lnk.right_line + 1

        if prev_l < left_count or prev_r < right_count:
            segments.append(((prev_l, left_count), (prev_r, right_count)))

        return segments