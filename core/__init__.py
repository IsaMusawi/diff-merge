"""Core diffing, filtering, and SQLite persistence engines for PyMerge."""

from core.diff_engine import (
    AlignedRow,
    DiffEngine,
    DiffHunk,
    DiffResult,
    DiffStats,
    FoldRegion,
    InlineSpan,
)
from core.filters import FilterConfig, LineNormalizer, validate_regex
from core.storage import HistoryRecord, SnapshotRecord, StorageManager

__all__ = [
    "AlignedRow",
    "DiffEngine",
    "DiffHunk",
    "DiffResult",
    "DiffStats",
    "FilterConfig",
    "FoldRegion",
    "HistoryRecord",
    "InlineSpan",
    "LineNormalizer",
    "SnapshotRecord",
    "StorageManager",
    "validate_regex",
]
