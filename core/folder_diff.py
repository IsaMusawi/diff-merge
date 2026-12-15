"""2-way recursive folder comparison and one-way sync engine for PyMerge."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from core.filters import FilterConfig, LineNormalizer

FolderEntryStatus = Literal["identical", "modified", "only_source", "only_target"]

DEFAULT_IGNORED_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".venv",
        "venv",
        "node_modules",
        ".DS_Store",
        "Thumbs.db",
    }
)


@dataclass(slots=True)
class FolderDiffEntry:
    """Represents a single relative file path compared between Source and Target folders."""

    rel_path: str
    status: FolderEntryStatus
    source_path: Path | None
    target_path: Path | None
    source_size: int | None
    target_size: int | None
    source_mtime: float | None
    target_mtime: float | None
    is_binary: bool = False


@dataclass(slots=True)
class FolderDiffStats:
    """Summary counts for a folder comparison."""

    total_files: int = 0
    modified_files: int = 0
    only_source_files: int = 0
    only_target_files: int = 0
    identical_files: int = 0


@dataclass(slots=True)
class FolderDiffResult:
    """Complete result of comparing two directory trees."""

    source_root: Path
    target_root: Path
    entries: list[FolderDiffEntry]
    stats: FolderDiffStats


class FolderDiffEngine:
    """Recursively compares two directories and supports Target -> Source file sync."""

    def __init__(self, ignored_names: set[str] | None = None) -> None:
        self.ignored_names: set[str] = (
            set(ignored_names) if ignored_names is not None else set(DEFAULT_IGNORED_NAMES)
        )

    def _collect_files(self, root: Path) -> dict[str, Path]:
        collected: dict[str, Path] = {}
        if not root.exists() or not root.is_dir():
            return collected

        def _walk(current: Path) -> None:
            try:
                children = sorted(current.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                return
            for child in children:
                if child.name in self.ignored_names:
                    continue
                if child.is_dir():
                    _walk(child)
                elif child.is_file():
                    rel = child.relative_to(root).as_posix()
                    collected[rel] = child

        _walk(root)
        return collected

    @staticmethod
    def _is_binary_file(path: Path) -> bool:
        try:
            with path.open("rb") as fh:
                chunk = fh.read(8192)
            return b"\x00" in chunk
        except OSError:
            return True

    def _files_equal(
        self,
        src: Path,
        tgt: Path,
        filter_config: FilterConfig | None,
    ) -> tuple[bool, bool]:
        """Return (is_equal, is_binary)."""
        is_bin = self._is_binary_file(src) or self._is_binary_file(tgt)
        if is_bin:
            if src.stat().st_size != tgt.stat().st_size:
                return False, True
            with src.open("rb") as f1, tgt.open("rb") as f2:
                while True:
                    b1 = f1.read(65536)
                    b2 = f2.read(65536)
                    if b1 != b2:
                        return False, True
                    if not b1:
                        return True, True

        has_active_text_filter = filter_config is not None and (
            filter_config.ignore_whitespace
            or filter_config.ignore_eol
            or filter_config.ignore_case
            or bool(filter_config.regex_patterns)
        )

        if not has_active_text_filter:
            if src.stat().st_size != tgt.stat().st_size:
                return False, False
            return src.read_bytes() == tgt.read_bytes(), False

        src_text = src.read_text(encoding="utf-8", errors="replace")
        tgt_text = tgt.read_text(encoding="utf-8", errors="replace")

        normalizer = LineNormalizer(filter_config)
        src_eol = normalizer.detect_eol(src_text)
        tgt_eol = normalizer.detect_eol(tgt_text)
        norm_src = normalizer.normalize_lines(normalizer.split_lines(src_text), eol_marker=src_eol)
        norm_tgt = normalizer.normalize_lines(normalizer.split_lines(tgt_text), eol_marker=tgt_eol)
        return norm_src == norm_tgt, False

    def compare_folders(
        self,
        source_root: Path,
        target_root: Path,
        filter_config: FilterConfig | None = None,
    ) -> FolderDiffResult:
        src_files = self._collect_files(source_root)
        tgt_files = self._collect_files(target_root)
        all_rel_paths = sorted(set(src_files.keys()) | set(tgt_files.keys()))

        entries: list[FolderDiffEntry] = []
        stats = FolderDiffStats(total_files=len(all_rel_paths))

        for rel in all_rel_paths:
            s_path = src_files.get(rel)
            t_path = tgt_files.get(rel)

            if s_path is not None and t_path is None:
                st = s_path.stat()
                stats.only_source_files += 1
                entries.append(
                    FolderDiffEntry(
                        rel_path=rel,
                        status="only_source",
                        source_path=s_path,
                        target_path=None,
                        source_size=st.st_size,
                        target_size=None,
                        source_mtime=st.st_mtime,
                        target_mtime=None,
                    )
                )
            elif s_path is None and t_path is not None:
                st = t_path.stat()
                stats.only_target_files += 1
                entries.append(
                    FolderDiffEntry(
                        rel_path=rel,
                        status="only_target",
                        source_path=None,
                        target_path=t_path,
                        source_size=None,
                        target_size=st.st_size,
                        source_mtime=None,
                        target_mtime=st.st_mtime,
                    )
                )
            elif s_path is not None and t_path is not None:
                s_st = s_path.stat()
                t_st = t_path.stat()
                equal, is_bin = self._files_equal(s_path, t_path, filter_config)
                status: FolderEntryStatus = "identical" if equal else "modified"
                if equal:
                    stats.identical_files += 1
                else:
                    stats.modified_files += 1
                entries.append(
                    FolderDiffEntry(
                        rel_path=rel,
                        status=status,
                        source_path=s_path,
                        target_path=t_path,
                        source_size=s_st.st_size,
                        target_size=t_st.st_size,
                        source_mtime=s_st.st_mtime,
                        target_mtime=t_st.st_mtime,
                        is_binary=is_bin,
                    )
                )

        return FolderDiffResult(
            source_root=source_root,
            target_root=target_root,
            entries=entries,
            stats=stats,
        )

    @staticmethod
    def copy_target_to_source(
        source_root: Path,
        entry: FolderDiffEntry,
    ) -> Path | None:
        """Copy a file from Target folder into Source folder (overwriting or creating)."""
        if entry.target_path is None or not entry.target_path.exists():
            return None
        dest_path = source_root / Path(entry.rel_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry.target_path, dest_path)
        return dest_path
