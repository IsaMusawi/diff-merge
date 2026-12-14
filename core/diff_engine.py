"""2-way line and character-level diff engine with controlled one-way merge operations."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Literal

from core.filters import FilterConfig, LineNormalizer

DiffStatus = Literal["equal", "replace", "delete", "insert"]


@dataclass(slots=True)
class InlineSpan:
    """Character-level diff highlight span within a single line."""

    start: int
    end: int
    tag: Literal["replace", "delete", "insert"]


@dataclass(slots=True)
class AlignedRow:
    """Represents one visually aligned row across Source (left) and Target (right)."""

    row_index: int
    hunk_id: int | None
    status: DiffStatus
    source_line_no: int | None
    target_line_no: int | None
    source_insert_idx: int
    source_text: str
    target_text: str
    source_spans: list[InlineSpan] = field(default_factory=list)
    target_spans: list[InlineSpan] = field(default_factory=list)

    @property
    def is_source_spacer(self) -> bool:
        return self.source_line_no is None

    @property
    def is_target_spacer(self) -> bool:
        return self.target_line_no is None


@dataclass(slots=True)
class DiffHunk:
    """A contiguous block of differences between Source and Target."""

    hunk_id: int
    status: Literal["replace", "delete", "insert"]
    row_start: int
    row_end: int
    source_start: int
    source_end: int
    target_start: int
    target_end: int
    summary: str


@dataclass(slots=True)
class FoldRegion:
    """A collapsible block of unchanged rows between diff hunks."""

    fold_id: int
    row_start: int
    row_end: int
    collapsed: bool = True

    @property
    def line_count(self) -> int:
        return max(0, self.row_end - self.row_start)


@dataclass(slots=True)
class DiffStats:
    """Summary counts for a 2-way diff result."""

    added_lines: int = 0
    deleted_lines: int = 0
    modified_lines: int = 0
    unchanged_lines: int = 0
    hunk_count: int = 0


@dataclass(slots=True)
class DiffResult:
    """Complete aligned 2-way comparison output."""

    rows: list[AlignedRow]
    hunks: list[DiffHunk]
    fold_regions: list[FoldRegion]
    stats: DiffStats
    source_eol: str
    target_eol: str


class DiffEngine:
    """Computes side-by-side 2-way diffs and executes controlled Target -> Source merges."""

    def __init__(self, context_lines: int = 3) -> None:
        self.context_lines = max(0, context_lines)

    @staticmethod
    def _compute_inline_spans(
        source_line: str,
        target_line: str,
    ) -> tuple[list[InlineSpan], list[InlineSpan]]:
        """Compute character-level changed ranges for a modified line pair."""
        src_spans: list[InlineSpan] = []
        tgt_spans: list[InlineSpan] = []

        if source_line == target_line:
            return src_spans, tgt_spans

        matcher = difflib.SequenceMatcher(None, source_line, target_line, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            if tag == "replace":
                if i2 > i1:
                    src_spans.append(InlineSpan(start=i1, end=i2, tag="replace"))
                if j2 > j1:
                    tgt_spans.append(InlineSpan(start=j1, end=j2, tag="replace"))
            elif tag == "delete":
                if i2 > i1:
                    src_spans.append(InlineSpan(start=i1, end=i2, tag="delete"))
            elif tag == "insert":
                if j2 > j1:
                    tgt_spans.append(InlineSpan(start=j1, end=j2, tag="insert"))

        return src_spans, tgt_spans

    def _build_fold_regions(self, rows: list[AlignedRow]) -> list[FoldRegion]:
        """Identify collapsible runs of unchanged rows while keeping context padding."""
        regions: list[FoldRegion] = []
        total = len(rows)
        if total == 0:
            return regions

        idx = 0
        while idx < total:
            if rows[idx].status != "equal":
                idx += 1
                continue

            run_start = idx
            while idx < total and rows[idx].status == "equal":
                idx += 1
            run_end = idx

            fold_start = run_start + self.context_lines if run_start > 0 else run_start
            fold_end = run_end - self.context_lines if run_end < total else run_end

            # Require at least 3 rows so collapsing hides at least 2 lines under the fold header
            if fold_end - fold_start >= 3:
                regions.append(
                    FoldRegion(
                        fold_id=len(regions),
                        row_start=fold_start,
                        row_end=fold_end,
                        collapsed=True,
                    )
                )

        return regions

    def compute_diff(
        self,
        source_text: str,
        target_text: str,
        filter_config: FilterConfig | None = None,
    ) -> DiffResult:
        """Align Source and Target texts into rows, hunks, inline spans, and fold regions."""
        source_eol = LineNormalizer.detect_eol(source_text)
        target_eol = LineNormalizer.detect_eol(target_text)

        src_lines = LineNormalizer.split_lines(source_text)
        tgt_lines = LineNormalizer.split_lines(target_text)

        normalizer = LineNormalizer(filter_config)
        norm_src = normalizer.normalize_lines(src_lines, eol_marker=source_eol)
        norm_tgt = normalizer.normalize_lines(tgt_lines, eol_marker=target_eol)

        matcher = difflib.SequenceMatcher(None, norm_src, norm_tgt, autojunk=False)

        rows: list[AlignedRow] = []
        hunks: list[DiffHunk] = []
        stats = DiffStats()

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                for offset in range(i2 - i1):
                    s_idx = i1 + offset
                    t_idx = j1 + offset
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=None,
                            status="equal",
                            source_line_no=s_idx + 1,
                            target_line_no=t_idx + 1,
                            source_insert_idx=s_idx,
                            source_text=src_lines[s_idx],
                            target_text=tgt_lines[t_idx],
                        )
                    )
                    stats.unchanged_lines += 1
                continue

            hunk_status: Literal["replace", "delete", "insert"] = (
                "replace" if tag == "replace" else ("delete" if tag == "delete" else "insert")
            )
            hunk_id = len(hunks)
            row_start = len(rows)

            src_count = i2 - i1
            tgt_count = j2 - j1
            pair_count = max(src_count, tgt_count)

            for k in range(pair_count):
                has_src = k < src_count
                has_tgt = k < tgt_count

                if has_src and has_tgt:
                    s_idx = i1 + k
                    t_idx = j1 + k
                    s_text = src_lines[s_idx]
                    t_text = tgt_lines[t_idx]
                    s_spans, t_spans = self._compute_inline_spans(s_text, t_text)
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="replace",
                            source_line_no=s_idx + 1,
                            target_line_no=t_idx + 1,
                            source_insert_idx=s_idx,
                            source_text=s_text,
                            target_text=t_text,
                            source_spans=s_spans,
                            target_spans=t_spans,
                        )
                    )
                    stats.modified_lines += 1
                elif has_src:
                    s_idx = i1 + k
                    s_text = src_lines[s_idx]
                    s_spans = [InlineSpan(0, len(s_text), "delete")] if s_text else []
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="delete",
                            source_line_no=s_idx + 1,
                            target_line_no=None,
                            source_insert_idx=s_idx,
                            source_text=s_text,
                            target_text="",
                            source_spans=s_spans,
                            target_spans=[],
                        )
                    )
                    stats.deleted_lines += 1
                else:
                    t_idx = j1 + k
                    t_text = tgt_lines[t_idx]
                    t_spans = [InlineSpan(0, len(t_text), "insert")] if t_text else []
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="insert",
                            source_line_no=None,
                            target_line_no=t_idx + 1,
                            source_insert_idx=i2,
                            source_text="",
                            target_text=t_text,
                            source_spans=[],
                            target_spans=t_spans,
                        )
                    )
                    stats.added_lines += 1

            summary = (
                f"Hunk #{hunk_id + 1}: {hunk_status} "
                f"(src {i1 + 1}..{i2}, tgt {j1 + 1}..{j2})"
            )
            hunks.append(
                DiffHunk(
                    hunk_id=hunk_id,
                    status=hunk_status,
                    row_start=row_start,
                    row_end=len(rows),
                    source_start=i1,
                    source_end=i2,
                    target_start=j1,
                    target_end=j2,
                    summary=summary,
                )
            )

        stats.hunk_count = len(hunks)
        fold_regions = self._build_fold_regions(rows)

        return DiffResult(
            rows=rows,
            hunks=hunks,
            fold_regions=fold_regions,
            stats=stats,
            source_eol=source_eol,
            target_eol=target_eol,
        )

    @staticmethod
    def _join_lines(lines: list[str], eol_style: str) -> str:
        sep = "\r\n" if eol_style == "CRLF" else "\n"
        return sep.join(lines)

    def apply_hunk_to_source(
        self,
        source_text: str,
        target_text: str,
        hunk: DiffHunk,
    ) -> str:
        """Replace Source lines in a diff hunk with the corresponding Target lines."""
        source_eol = LineNormalizer.detect_eol(source_text)
        src_lines = LineNormalizer.split_lines(source_text)
        tgt_lines = LineNormalizer.split_lines(target_text)

        replacement = tgt_lines[hunk.target_start : hunk.target_end]
        merged_lines = (
            src_lines[: hunk.source_start]
            + replacement
            + src_lines[hunk.source_end :]
        )
        return self._join_lines(merged_lines, source_eol)

    def apply_single_row_to_source(
        self,
        source_text: str,
        row: AlignedRow,
    ) -> str:
        """Apply a single aligned row change from Target into Source."""
        source_eol = LineNormalizer.detect_eol(source_text)
        src_lines = LineNormalizer.split_lines(source_text)

        if row.status == "replace" and row.source_line_no is not None:
            idx = row.source_line_no - 1
            if 0 <= idx < len(src_lines):
                src_lines[idx] = row.target_text
        elif row.status == "delete" and row.source_line_no is not None:
            idx = row.source_line_no - 1
            if 0 <= idx < len(src_lines):
                del src_lines[idx]
        elif row.status == "insert" and row.source_line_no is None:
            insert_at = max(0, min(row.source_insert_idx, len(src_lines)))
            src_lines.insert(insert_at, row.target_text)

        return self._join_lines(src_lines, source_eol)

    def apply_all_hunks_to_source(
        self,
        source_text: str,
        target_text: str,
        filter_config: FilterConfig | None = None,
    ) -> str:
        """Apply all active difference hunks from Target into Source."""
        source_eol = LineNormalizer.detect_eol(source_text)
        result = self.compute_diff(source_text, target_text, filter_config=filter_config)
        if not result.hunks:
            return source_text

        src_lines = LineNormalizer.split_lines(source_text)
        tgt_lines = LineNormalizer.split_lines(target_text)

        for hunk in reversed(result.hunks):
            src_lines[hunk.source_start : hunk.source_end] = tgt_lines[
                hunk.target_start : hunk.target_end
            ]

        return self._join_lines(src_lines, source_eol)
