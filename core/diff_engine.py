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
        self.context_lines = max(1, context_lines)

    def compute_diff(
        self,
        source_text: str,
        target_text: str,
        filter_config: FilterConfig | None = None,
    ) -> DiffResult:
        """Compute line-level alignment, inline character spans, hunks, and fold regions."""
        normalizer = LineNormalizer(filter_config)
        source_eol = normalizer.detect_eol(source_text)
        target_eol = normalizer.detect_eol(target_text)

        raw_source = normalizer.split_lines(source_text)
        raw_target = normalizer.split_lines(target_text)

        norm_source = normalizer.normalize_lines(raw_source, eol_marker=source_eol)
        norm_target = normalizer.normalize_lines(raw_target, eol_marker=target_eol)

        matcher = difflib.SequenceMatcher(None, norm_source, norm_target, autojunk=False)
        opcodes = matcher.get_opcodes()

        rows: list[AlignedRow] = []
        hunks: list[DiffHunk] = []
        stats = DiffStats()

        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                for offset in range(i2 - i1):
                    src_idx = i1 + offset
                    tgt_idx = j1 + offset
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=None,
                            status="equal",
                            source_line_no=src_idx + 1,
                            target_line_no=tgt_idx + 1,
                            source_insert_idx=src_idx,
                            source_text=raw_source[src_idx],
                            target_text=raw_target[tgt_idx],
                        )
                    )
                    stats.unchanged_lines += 1
                continue

            hunk_id = len(hunks)
            row_start = len(rows)
            src_len = i2 - i1
            tgt_len = j2 - j1

            if tag == "replace":
                paired = min(src_len, tgt_len)
                for k in range(paired):
                    src_idx = i1 + k
                    tgt_idx = j1 + k
                    src_line = raw_source[src_idx]
                    tgt_line = raw_target[tgt_idx]
                    src_spans, tgt_spans = self._compute_inline_spans(src_line, tgt_line)
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="replace",
                            source_line_no=src_idx + 1,
                            target_line_no=tgt_idx + 1,
                            source_insert_idx=src_idx,
                            source_text=src_line,
                            target_text=tgt_line,
                            source_spans=src_spans,
                            target_spans=tgt_spans,
                        )
                    )
                    stats.modified_lines += 1

                if src_len > paired:
                    for k in range(paired, src_len):
                        src_idx = i1 + k
                        rows.append(
                            AlignedRow(
                                row_index=len(rows),
                                hunk_id=hunk_id,
                                status="delete",
                                source_line_no=src_idx + 1,
                                target_line_no=None,
                                source_insert_idx=src_idx,
                                source_text=raw_source[src_idx],
                                target_text="",
                            )
                        )
                        stats.deleted_lines += 1

                if tgt_len > paired:
                    for k in range(paired, tgt_len):
                        tgt_idx = j1 + k
                        rows.append(
                            AlignedRow(
                                row_index=len(rows),
                                hunk_id=hunk_id,
                                status="insert",
                                source_line_no=None,
                                target_line_no=tgt_idx + 1,
                                source_insert_idx=i2,
                                source_text="",
                                target_text=raw_target[tgt_idx],
                            )
                        )
                        stats.added_lines += 1

                summary = f"Replace Source L{i1 + 1}–{i2} with Target L{j1 + 1}–{j2}"
                hunk_status: Literal["replace", "delete", "insert"] = "replace"

            elif tag == "delete":
                for k in range(src_len):
                    src_idx = i1 + k
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="delete",
                            source_line_no=src_idx + 1,
                            target_line_no=None,
                            source_insert_idx=src_idx,
                            source_text=raw_source[src_idx],
                            target_text="",
                        )
                    )
                    stats.deleted_lines += 1

                summary = f"Remove Source-only L{i1 + 1}–{i2}"
                hunk_status = "delete"

            else:  # tag == "insert"
                for k in range(tgt_len):
                    tgt_idx = j1 + k
                    rows.append(
                        AlignedRow(
                            row_index=len(rows),
                            hunk_id=hunk_id,
                            status="insert",
                            source_line_no=None,
                            target_line_no=tgt_idx + 1,
                            source_insert_idx=i1,
                            source_text="",
                            target_text=raw_target[tgt_idx],
                        )
                    )
                    stats.added_lines += 1

                summary = f"Insert Target L{j1 + 1}–{j2} at Source L{i1 + 1}"
                hunk_status = "insert"

            row_end = len(rows)
            hunks.append(
                DiffHunk(
                    hunk_id=hunk_id,
                    status=hunk_status,
                    row_start=row_start,
                    row_end=row_end,
                    source_start=i1,
                    source_end=i2,
                    target_start=j1,
                    target_end=j2,
                    summary=summary,
                )
            )

        stats.hunk_count = len(hunks)
        fold_regions = self._compute_fold_regions(rows)

        return DiffResult(
            rows=rows,
            hunks=hunks,
            fold_regions=fold_regions,
            stats=stats,
            source_eol=source_eol,
            target_eol=target_eol,
        )

    @staticmethod
    def _compute_inline_spans(
        source_line: str,
        target_line: str,
    ) -> tuple[list[InlineSpan], list[InlineSpan]]:
        """Compute intra-line character spans for modified line pairs."""
        if not source_line and not target_line:
            return [], []

        char_matcher = difflib.SequenceMatcher(None, source_line, target_line, autojunk=False)
        if char_matcher.quick_ratio() < 0.25:
            return [], []

        src_spans: list[InlineSpan] = []
        tgt_spans: list[InlineSpan] = []

        for tag, i1, i2, j1, j2 in char_matcher.get_opcodes():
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

    def _compute_fold_regions(self, rows: list[AlignedRow]) -> list[FoldRegion]:
        """Identify contiguous runs of equal rows eligible for context folding."""
        regions: list[FoldRegion] = []
        total = len(rows)
        if total == 0:
            return regions

        idx = 0
        min_collapsible = self.context_lines * 2 + 2

        while idx < total:
            if rows[idx].status != "equal":
                idx += 1
                continue

            run_start = idx
            while idx < total and rows[idx].status == "equal":
                idx += 1
            run_end = idx

            top_pad = 0 if run_start == 0 else self.context_lines
            bottom_pad = 0 if run_end == total else self.context_lines

            fold_start = run_start + top_pad
            fold_end = run_end - bottom_pad

            if fold_end - fold_start >= max(3, min_collapsible - (top_pad + bottom_pad)):
                regions.append(
                    FoldRegion(
                        fold_id=len(regions),
                        row_start=fold_start,
                        row_end=fold_end,
                        collapsed=True,
                    )
                )

        return regions

    @staticmethod
    def _join_with_eol(lines: list[str], eol_style: str, had_trailing_newline: bool) -> str:
        """Reconstruct buffer text preserving original line-ending style."""
        sep = "\r\n" if eol_style == "CRLF" else "\n"
        if not lines:
            return ""
        joined = sep.join(lines)
        if had_trailing_newline:
            joined += sep
        return joined

    def apply_hunk_to_source(
        self,
        source_text: str,
        target_text: str,
        hunk: DiffHunk,
    ) -> str:
        """Merge a single DiffHunk from Target into Source (one-way)."""
        eol_style = LineNormalizer.detect_eol(source_text)
        had_trailing_nl = source_text.endswith(("\n", "\r"))

        source_lines = LineNormalizer.split_lines(source_text)
        target_lines = LineNormalizer.split_lines(target_text)

        incoming_slice = target_lines[hunk.target_start : hunk.target_end]
        merged_lines = (
            source_lines[: hunk.source_start]
            + incoming_slice
            + source_lines[hunk.source_end :]
        )
        return self._join_with_eol(merged_lines, eol_style, had_trailing_nl)

    def apply_single_row_to_source(
        self,
        source_text: str,
        row: AlignedRow,
    ) -> str:
        """Merge a single AlignedRow change from Target into Source."""
        if row.status == "equal":
            return source_text

        eol_style = LineNormalizer.detect_eol(source_text)
        had_trailing_nl = source_text.endswith(("\n", "\r"))
        source_lines = LineNormalizer.split_lines(source_text)

        if row.status == "replace" and row.source_line_no is not None:
            idx = row.source_line_no - 1
            if 0 <= idx < len(source_lines):
                source_lines[idx] = row.target_text
        elif row.status == "delete" and row.source_line_no is not None:
            idx = row.source_line_no - 1
            if 0 <= idx < len(source_lines):
                del source_lines[idx]
        elif row.status == "insert":
            insert_at = max(0, min(row.source_insert_idx, len(source_lines)))
            source_lines.insert(insert_at, row.target_text)

        return self._join_with_eol(source_lines, eol_style, had_trailing_nl)

    def apply_all_hunks_to_source(
        self,
        source_text: str,
        target_text: str,
        filter_config: FilterConfig | None = None,
    ) -> str:
        """Merge all active hunks from Target into Source."""
        diff_res = self.compute_diff(source_text, target_text, filter_config=filter_config)
        if not diff_res.hunks:
            return source_text

        eol_style = LineNormalizer.detect_eol(source_text)
        had_trailing_nl = source_text.endswith(("\n", "\r"))
        source_lines = LineNormalizer.split_lines(source_text)
        target_lines = LineNormalizer.split_lines(target_text)

        for hunk in reversed(diff_res.hunks):
            incoming = target_lines[hunk.target_start : hunk.target_end]
            source_lines = (
                source_lines[: hunk.source_start]
                + incoming
                + source_lines[hunk.source_end :]
            )

        return self._join_with_eol(source_lines, eol_style, had_trailing_nl)
