"""Core diffing, folder comparison, filtering, and SQLite persistence engines for PyMerge."""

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
from core.folder_diff import (
    DEFAULT_IGNORED_NAMES,
    FolderDiffEngine,
    FolderDiffEntry,
    FolderDiffResult,
    FolderDiffStats,
    FolderEntryStatus,
)
from core.storage import HistoryRecord, SnapshotRecord, StorageManager

__all__ = [
    "AlignedRow",
    "DEFAULT_IGNORED_NAMES",
    "DiffEngine",
    "DiffHunk",
    "DiffResult",
    "DiffStats",
    "FilterConfig",
    "FoldRegion",
    "FolderDiffEngine",
    "FolderDiffEntry",
    "FolderDiffResult",
    "FolderDiffStats",
    "FolderEntryStatus",
    "HistoryRecord",
    "InlineSpan",
    "LineNormalizer",
    "SnapshotRecord",
    "StorageManager",
    "validate_regex",
]
