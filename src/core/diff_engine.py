"""Mesin perbandingan Two-Way & Three-Way (baris + karakter in-line) serta Auto-Merge."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from enum import Enum

from diff_match_patch import diff_match_patch

from src.core.filters import FilterConfig, LinePreProcessor
from src.core.sync_links import SyncLinkManager


class DiffOpType(str, Enum):
    """Jenis operasi perubahan pada blok atau karakter."""

    EQUAL = "equal"
    INSERT = "insert"
    DELETE = "delete"
    REPLACE = "replace"


class MergeConflictStatus(str, Enum):
    """Status penggabungan tiga arah terhadap common ancestor."""

    UNCHANGED = "unchanged"
    LEFT_ONLY = "left_only"
    RIGHT_ONLY = "right_only"
    BOTH_IDENTICAL = "both_identical"
    CONFLICT = "conflict"


@dataclass(slots=True)
class InlineSpan:
    """Rentang karakter spesifik yang berubah di dalam satu baris."""

    start: int
    end: int
    op: DiffOpType


@dataclass(slots=True)
class DiffHunk:
    """Blok perubahan atau blok identik pada perbandingan Two-Way."""

    hunk_id: int
    op: DiffOpType
    left_start: int
    left_end: int
    right_start: int
    right_end: int
    left_lines: list[str]
    right_lines: list[str]
    inline_left: dict[int, list[InlineSpan]] = field(default_factory=dict)
    inline_right: dict[int, list[InlineSpan]] = field(default_factory=dict)
    is_collapsed: bool = False


@dataclass(slots=True)
class TwoWayDiffResult:
    """Hasil lengkap perbandingan Two-Way beserta statistik perubahan."""

    left_lines: list[str]
    right_lines: list[str]
    hunks: list[DiffHunk]
    stats: dict[str, int]


@dataclass(slots=True)
class ThreeWayHunk:
    """Blok penyelarasan Three-Way antara Left, Common Ancestor (Base), dan Right."""

    hunk_id: int
    status: MergeConflictStatus
    base_start: int
    base_end: int
    left_start: int
    left_end: int
    right_start: int
    right_end: int
    base_lines: list[str]
    left_lines: list[str]
    right_lines: list[str]
    resolved_lines: list[str] | None = None
    is_resolved: bool = False
    is_collapsed: bool = False
    inline_left: dict[int, list[InlineSpan]] = field(default_factory=dict)
    inline_right: dict[int, list[InlineSpan]] = field(default_factory=dict)


@dataclass(slots=True)
class ThreeWayDiffResult:
    """Hasil lengkap perbandingan Three-Way dan status auto-merge."""

    left_lines: list[str]
    base_lines: list[str]
    right_lines: list[str]
    hunks: list[ThreeWayHunk]
    stats: dict[str, int]


class DiffEngine:
    """Algoritma diff tingkat baris (SequenceMatcher) & karakter (diff-match-patch)."""

    def __init__(self) -> None:
        self._dmp = diff_match_patch()
        self._dmp.Diff_Timeout = 1.5

    def compute_inline_spans(
        self,
        left_line: str,
        right_line: str,
    ) -> tuple[list[InlineSpan], list[InlineSpan]]:
        """Menghitung rentang karakter yang berubah di dalam pasangan baris yang dimodifikasi."""
        diffs = self._dmp.diff_main(left_line, right_line)
        self._dmp.diff_cleanupSemantic(diffs)

        left_spans: list[InlineSpan] = []
        right_spans: list[InlineSpan] = []
        left_pos = 0
        right_pos = 0

        for op, text in diffs:
            length = len(text)
            if length == 0:
                continue
            if op == 0:  # EQUAL
                left_pos += length
                right_pos += length
            elif op == -1:  # DELETE (ada di kiri)
                left_spans.append(InlineSpan(start=left_pos, end=left_pos + length, op=DiffOpType.DELETE))
                left_pos += length
            elif op == 1:  # INSERT (ada di kanan)
                right_spans.append(InlineSpan(start=right_pos, end=right_pos + length, op=DiffOpType.INSERT))
                right_pos += length

        return left_spans, right_spans

    def _compute_block_inline(
        self,
        left_block: list[str],
        right_block: list[str],
    ) -> tuple[dict[int, list[InlineSpan]], dict[int, list[InlineSpan]]]:
        """Menghitung sorotan in-line untuk baris-baris berpasangan pada blok REPLACE."""
        inline_left: dict[int, list[InlineSpan]] = {}
        inline_right: dict[int, list[InlineSpan]] = {}
        pair_count = min(len(left_block), len(right_block))

        for idx in range(pair_count):
            l_spans, r_spans = self.compute_inline_spans(left_block[idx], right_block[idx])
            if l_spans:
                inline_left[idx] = l_spans
            if r_spans:
                inline_right[idx] = r_spans

        # Baris sisa yang tidak memiliki pasangan langsung ditandai penuh
        for idx in range(pair_count, len(left_block)):
            if left_block[idx]:
                inline_left[idx] = [InlineSpan(0, len(left_block[idx]), DiffOpType.DELETE)]
        for idx in range(pair_count, len(right_block)):
            if right_block[idx]:
                inline_right[idx] = [InlineSpan(0, len(right_block[idx]), DiffOpType.INSERT)]

        return inline_left, inline_right

    def compute_two_way(
        self,
        left_text: str,
        right_text: str,
        filter_config: FilterConfig | None = None,
        sync_links: SyncLinkManager | None = None,
    ) -> TwoWayDiffResult:
        """Menjalankan perbandingan Two-Way dengan dukungan filter dan Synchronization Links."""
        preprocessor = LinePreProcessor(filter_config)
        left_raw = preprocessor.split_lines(left_text)
        right_raw = preprocessor.split_lines(right_text)

        left_norm = preprocessor.normalize_lines(left_raw)
        right_norm = preprocessor.normalize_lines(right_raw)

        segments = (
            sync_links.partition_two_way(len(left_raw), len(right_raw))
            if sync_links is not None
            else [((0, len(left_raw)), (0, len(right_raw)))]
        )

        hunks: list[DiffHunk] = []
        hunk_counter = 0
        stats = {"inserted": 0, "deleted": 0, "changed": 0, "unchanged": 0}

        for (l_seg_start, l_seg_end), (r_seg_start, r_seg_end) in segments:
            matcher = difflib.SequenceMatcher(
                None,
                left_norm[l_seg_start:l_seg_end],
                right_norm[r_seg_start:r_seg_end],
                autojunk=False,
            )

            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                abs_l1 = l_seg_start + i1
                abs_l2 = l_seg_start + i2
                abs_r1 = r_seg_start + j1
                abs_r2 = r_seg_start + j2

                l_slice = left_raw[abs_l1:abs_l2]
                r_slice = right_raw[abs_r1:abs_r2]

                if tag == "equal":
                    op = DiffOpType.EQUAL
                    stats["unchanged"] += len(l_slice)
                    inline_l, inline_r = {}, {}
                elif tag == "insert":
                    op = DiffOpType.INSERT
                    stats["inserted"] += len(r_slice)
                    inline_l, inline_r = {}, {}
                elif tag == "delete":
                    op = DiffOpType.DELETE
                    stats["deleted"] += len(l_slice)
                    inline_l, inline_r = {}, {}
                else:
                    op = DiffOpType.REPLACE
                    stats["changed"] += max(len(l_slice), len(r_slice))
                    inline_l, inline_r = self._compute_block_inline(l_slice, r_slice)

                hunks.append(
                    DiffHunk(
                        hunk_id=hunk_counter,
                        op=op,
                        left_start=abs_l1,
                        left_end=abs_l2,
                        right_start=abs_r1,
                        right_end=abs_r2,
                        left_lines=l_slice,
                        right_lines=r_slice,
                        inline_left=inline_l,
                        inline_right=inline_r,
                    )
                )
                hunk_counter += 1

        return TwoWayDiffResult(
            left_lines=left_raw,
            right_lines=right_raw,
            hunks=hunks,
            stats=stats,
        )

    @staticmethod
    def _collect_side_changes(
        base_norm: list[str],
        side_norm: list[str],
    ) -> list[tuple[int, int, int, int]]:
        """Mengumpulkan daftar interval perubahan (b1, b2, s1, s2) relatif terhadap base."""
        matcher = difflib.SequenceMatcher(None, base_norm, side_norm, autojunk=False)
        changes: list[tuple[int, int, int, int]] = []
        for tag, b1, b2, s1, s2 in matcher.get_opcodes():
            if tag != "equal":
                changes.append((b1, b2, s1, s2))
        return changes

    @staticmethod
    def _project_side_range(
        changes: list[tuple[int, int, int, int]],
        base_start: int,
        base_end: int,
        side_total: int,
    ) -> tuple[int, int]:
        """Memetakan rentang baris pada common ancestor [base_start, base_end) ke koordinat sisi target."""
        # Hitung offset kumulatif sebelum base_start dan sesudah base_end
        delta_before = 0
        for b1, b2, s1, s2 in changes:
            if b2 < base_start or (b2 == base_start and b1 < base_start):
                delta_before += (s2 - s1) - (b2 - b1)
            elif b1 == base_start and b2 == base_start and base_start == base_end:
                # Pure insertion tepat pada titik base_start
                return s1, s2

        side_start = max(0, min(side_total, base_start + delta_before))

        delta_until_end = 0
        for b1, b2, s1, s2 in changes:
            if b2 <= base_end:
                delta_until_end += (s2 - s1) - (b2 - b1)
            elif b1 < base_end < b2:
                # Perubahan melingkupi batas base_end; ambil ujung akhir perubahan sisi tersebut
                return side_start, s2

        side_end = max(side_start, min(side_total, base_end + delta_until_end))
        return side_start, side_end

    def compute_three_way(
        self,
        left_text: str,
        base_text: str,
        right_text: str,
        filter_config: FilterConfig | None = None,
    ) -> ThreeWayDiffResult:
        """Menjalankan perbandingan Three-Way dengan Common Ancestor di panel tengah."""
        preprocessor = LinePreProcessor(filter_config)
        left_raw = preprocessor.split_lines(left_text)
        base_raw = preprocessor.split_lines(base_text)
        right_raw = preprocessor.split_lines(right_text)

        left_norm = preprocessor.normalize_lines(left_raw)
        base_norm = preprocessor.normalize_lines(base_raw)
        right_norm = preprocessor.normalize_lines(right_raw)

        left_changes = self._collect_side_changes(base_norm, left_norm)
        right_changes = self._collect_side_changes(base_norm, right_norm)

        # Gabungkan seluruh interval perubahan pada koordinat common ancestor (base)
        raw_intervals: list[tuple[int, int, bool, bool]] = []
        for b1, b2, _, _ in left_changes:
            raw_intervals.append((b1, b2, True, False))
        for b1, b2, _, _ in right_changes:
            raw_intervals.append((b1, b2, False, True))

        raw_intervals.sort(key=lambda item: (item[0], item[1]))

        merged_intervals: list[tuple[int, int, bool, bool]] = []
        for b1, b2, has_l, has_r in raw_intervals:
            if not merged_intervals:
                merged_intervals.append((b1, b2, has_l, has_r))
                continue
            prev_b1, prev_b2, prev_l, prev_r = merged_intervals[-1]
            # Interval bertumpang tindih atau berada di titik sisip yang sama
            overlaps = (b1 < prev_b2) or (b1 == prev_b1 and b2 == prev_b2)
            if overlaps:
                merged_intervals[-1] = (
                    min(prev_b1, b1),
                    max(prev_b2, b2),
                    prev_l or has_l,
                    prev_r or has_r,
                )
            else:
                merged_intervals.append((b1, b2, has_l, has_r))

        hunks: list[ThreeWayHunk] = []
        stats = {
            "left_only": 0,
            "right_only": 0,
            "both_identical": 0,
            "conflicts": 0,
            "unchanged": 0,
        }

        cur_b = 0
        cur_l = 0
        cur_r = 0
        hunk_id = 0

        for b1, b2, has_l, has_r in merged_intervals:
            # Blok identik sebelum interval perubahan ini
            if b1 > cur_b:
                eq_len = b1 - cur_b
                b_slice = base_raw[cur_b:b1]
                l_slice = left_raw[cur_l : cur_l + eq_len]
                r_slice = right_raw[cur_r : cur_r + eq_len]
                hunks.append(
                    ThreeWayHunk(
                        hunk_id=hunk_id,
                        status=MergeConflictStatus.UNCHANGED,
                        base_start=cur_b,
                        base_end=b1,
                        left_start=cur_l,
                        left_end=cur_l + eq_len,
                        right_start=cur_r,
                        right_end=cur_r + eq_len,
                        base_lines=b_slice,
                        left_lines=l_slice,
                        right_lines=r_slice,
                        resolved_lines=list(b_slice),
                        is_resolved=True,
                    )
                )
                hunk_id += 1
                stats["unchanged"] += eq_len
                cur_l += eq_len
                cur_r += eq_len

            l_start, l_end = self._project_side_range(left_changes, b1, b2, len(left_raw))
            r_start, r_end = self._project_side_range(right_changes, b1, b2, len(right_raw))
            l_start = max(cur_l, l_start)
            l_end = max(l_start, l_end)
            r_start = max(cur_r, r_start)
            r_end = max(r_start, r_end)

            b_slice = base_raw[b1:b2]
            l_slice = left_raw[l_start:l_end]
            r_slice = right_raw[r_start:r_end]

            l_norm_slice = left_norm[l_start:l_end]
            r_norm_slice = right_norm[r_start:r_end]

            if has_l and not has_r:
                status = MergeConflictStatus.LEFT_ONLY
                stats["left_only"] += 1
            elif has_r and not has_l:
                status = MergeConflictStatus.RIGHT_ONLY
                stats["right_only"] += 1
            elif l_norm_slice == r_norm_slice:
                status = MergeConflictStatus.BOTH_IDENTICAL
                stats["both_identical"] += 1
            else:
                status = MergeConflictStatus.CONFLICT
                stats["conflicts"] += 1

            inline_l, _ = self._compute_block_inline(l_slice, b_slice)
            inline_r, _ = self._compute_block_inline(r_slice, b_slice)

            hunks.append(
                ThreeWayHunk(
                    hunk_id=hunk_id,
                    status=status,
                    base_start=b1,
                    base_end=b2,
                    left_start=l_start,
                    left_end=l_end,
                    right_start=r_start,
                    right_end=r_end,
                    base_lines=b_slice,
                    left_lines=l_slice,
                    right_lines=r_slice,
                    resolved_lines=None,
                    is_resolved=False,
                    inline_left=inline_l,
                    inline_right=inline_r,
                )
            )
            hunk_id += 1
            cur_b = b2
            cur_l = l_end
            cur_r = r_end

        # Sisa baris identik di bagian akhir dokumen
        if cur_b < len(base_raw):
            rem_len = len(base_raw) - cur_b
            b_slice = base_raw[cur_b:]
            l_slice = left_raw[cur_l:]
            r_slice = right_raw[cur_r:]
            hunks.append(
                ThreeWayHunk(
                    hunk_id=hunk_id,
                    status=MergeConflictStatus.UNCHANGED,
                    base_start=cur_b,
                    base_end=len(base_raw),
                    left_start=cur_l,
                    left_end=len(left_raw),
                    right_start=cur_r,
                    right_end=len(right_raw),
                    base_lines=b_slice,
                    left_lines=l_slice,
                    right_lines=r_slice,
                    resolved_lines=list(b_slice),
                    is_resolved=True,
                )
            )
            stats["unchanged"] += rem_len

        return ThreeWayDiffResult(
            left_lines=left_raw,
            base_lines=base_raw,
            right_lines=right_raw,
            hunks=hunks,
            stats=stats,
        )

    def auto_merge_to_ancestor(
        self,
        diff_result: ThreeWayDiffResult,
    ) -> tuple[str, ThreeWayDiffResult]:
        """Menggabungkan perubahan non-konflik dari Kiri & Kanan ke Common Ancestor (panel tengah)."""
        merged_lines: list[str] = []

        for hunk in diff_result.hunks:
            if hunk.status == MergeConflictStatus.UNCHANGED:
                merged_lines.extend(hunk.base_lines)
            elif hunk.status in (MergeConflictStatus.LEFT_ONLY, MergeConflictStatus.BOTH_IDENTICAL):
                hunk.resolved_lines = list(hunk.left_lines)
                hunk.is_resolved = True
                merged_lines.extend(hunk.left_lines)
            elif hunk.status == MergeConflictStatus.RIGHT_ONLY:
                hunk.resolved_lines = list(hunk.right_lines)
                hunk.is_resolved = True
                merged_lines.extend(hunk.right_lines)
            elif hunk.status == MergeConflictStatus.CONFLICT:
                if hunk.is_resolved and hunk.resolved_lines is not None:
                    merged_lines.extend(hunk.resolved_lines)
                else:
                    # Pertahankan baris common ancestor asli agar pengguna dapat menyelesaikan konflik secara manual
                    merged_lines.extend(hunk.base_lines)

        merged_text = "\n".join(merged_lines)
        updated_result = self.compute_three_way(
            left_text="\n".join(diff_result.left_lines),
            base_text=merged_text,
            right_text="\n".join(diff_result.right_lines),
        )
        # Pertahankan penanda konflik pada blok yang masih bertentangan
        for hunk in updated_result.hunks:
            if hunk.status == MergeConflictStatus.CONFLICT:
                hunk.is_resolved = False

        return merged_text, updated_result

    @staticmethod
    def apply_hunk_two_way(
        left_text: str,
        right_text: str,
        hunk: DiffHunk,
        direction: str,
    ) -> tuple[str, str]:
        """Menyalin satu blok perubahan dari kiri ke kanan atau sebaliknya pada mode Two-Way."""
        left_lines = LinePreProcessor.split_lines(left_text)
        right_lines = LinePreProcessor.split_lines(right_text)

        if direction == "left_to_right":
            right_lines[hunk.right_start : hunk.right_end] = list(hunk.left_lines)
        elif direction == "right_to_left":
            left_lines[hunk.left_start : hunk.left_end] = list(hunk.right_lines)
        else:
            raise ValueError(f"Arah penyalinan tidak dikenal: {direction}")

        return "\n".join(left_lines), "\n".join(right_lines)