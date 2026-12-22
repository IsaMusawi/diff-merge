"""Pemindaian pohon direktori rekursif, inspeksi arsip .zip/.tar virtual, dan sinkronisasi satu arah ketat."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import tarfile
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from src.core.filters import FilterConfig, LinePreProcessor


class FileCompareStatus(str, Enum):
    """Status perbandingan item di dalam pohon direktori atau arsip virtual."""

    UNCHANGED = "unchanged"
    CHANGED = "changed"
    INSERTED = "inserted"  # Hanya ada di panel Target (kanan, modifiable)
    REMOVED = "removed"    # Hanya ada di panel Source (kiri, read-only)
    FOLDER = "folder"


@dataclass(slots=True)
class VirtualFileEntry:
    """Metadata berkas di dalam folder fisik maupun arsip .zip / .tar."""

    rel_path: str
    is_dir: bool
    full_ref: str
    size: int = 0
    mtime: float = 0.0
    archive_path: str | None = None
    member_name: str | None = None


@dataclass(slots=True)
class FolderEntryNode:
    """Simpul pohon hierarki perbandingan folder."""

    relative_path: str
    name: str
    is_dir: bool
    status: FileCompareStatus
    source_full_path: str | None = None
    target_full_path: str | None = None
    source_size: int | None = None
    target_size: int | None = None
    source_mtime: float | None = None
    target_mtime: float | None = None
    is_virtual_archive: bool = False
    children: list[FolderEntryNode] = field(default_factory=list)


class FolderScanner:
    """Pemindai direktori rekursif yang mendukung folder fisik dan arsip .zip / .tar sebagai folder virtual."""

    ARCHIVE_EXTENSIONS: tuple[str, ...] = (
        ".zip",
        ".tar",
        ".tar.gz",
        ".tgz",
        ".tar.bz2",
        ".tbz2",
        ".tar.xz",
        ".txz",
    )

    DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
        ".git",
        ".svn",
        ".hg",
        "__pycache__",
        ".DS_Store",
        "Thumbs.db",
    )

    @classmethod
    def is_archive_path(cls, path_str: str | Path) -> bool:
        """Memeriksa apakah path merujuk ke arsip .zip atau .tar yang didukung."""
        lower = str(path_str).lower()
        return any(lower.endswith(ext) for ext in cls.ARCHIVE_EXTENSIONS)

    @staticmethod
    def read_virtual_bytes(full_ref: str) -> bytes:
        """Membaca isi byte berkas baik dari disk maupun dari dalam arsip 'archive.zip::member/path'."""
        if "::" not in full_ref:
            return Path(full_ref).read_bytes()

        archive_file, member_name = full_ref.split("::", 1)
        lower = archive_file.lower()
        if lower.endswith(".zip"):
            with zipfile.ZipFile(archive_file, "r") as zf:
                return zf.read(member_name)
        with tarfile.open(archive_file, "r:*") as tf:
            extracted = tf.extractfile(member_name)
            if extracted is None:
                raise FileNotFoundError(f"Entri direktori tidak memiliki konten byte: {member_name}")
            return extracted.read()

    def _should_ignore(self, rel_path: str, ignore_patterns: list[str]) -> bool:
        parts = Path(rel_path).parts
        for part in parts:
            for pattern in ignore_patterns:
                if fnmatch.fnmatch(part, pattern) or fnmatch.fnmatch(rel_path, pattern):
                    return True
        return False

    def _collect_entries(
        self,
        root_str: str,
        ignore_patterns: list[str],
    ) -> dict[str, VirtualFileEntry]:
        """Mengumpulkan peta rel_path -> VirtualFileEntry dari folder fisik atau arsip virtual."""
        root_path = Path(root_str).resolve()
        if not root_path.exists():
            raise FileNotFoundError(f"Path sumber/target tidak ditemukan: {root_path}")

        entries: dict[str, VirtualFileEntry] = {}

        if root_path.is_file() and self.is_archive_path(root_path):
            lower = root_path.name.lower()
            if lower.endswith(".zip"):
                with zipfile.ZipFile(root_path, "r") as zf:
                    for info in zf.infolist():
                        norm_rel = info.filename.strip("/")
                        if not norm_rel or self._should_ignore(norm_rel, ignore_patterns):
                            continue
                        is_dir = info.is_dir() or info.filename.endswith("/")
                        entries[norm_rel] = VirtualFileEntry(
                            rel_path=norm_rel,
                            is_dir=is_dir,
                            full_ref=f"{root_path}::{info.filename}",
                            size=0 if is_dir else int(info.file_size),
                            mtime=0.0,
                            archive_path=str(root_path),
                            member_name=info.filename,
                        )
            else:
                with tarfile.open(root_path, "r:*") as tf:
                    for member in tf.getmembers():
                        norm_rel = member.name.lstrip("./").strip("/")
                        if not norm_rel or self._should_ignore(norm_rel, ignore_patterns):
                            continue
                        is_dir = member.isdir()
                        entries[norm_rel] = VirtualFileEntry(
                            rel_path=norm_rel,
                            is_dir=is_dir,
                            full_ref=f"{root_path}::{member.name}",
                            size=0 if is_dir else int(member.size),
                            mtime=float(member.mtime),
                            archive_path=str(root_path),
                            member_name=member.name,
                        )
            return entries

        if not root_path.is_dir():
            raise NotADirectoryError(f"Path bukan direktori maupun arsip didukung: {root_path}")

        for current_root, dir_names, file_names in os.walk(root_path):
            current_path = Path(current_root)
            rel_dir = current_path.relative_to(root_path).as_posix()
            if rel_dir != "." and self._should_ignore(rel_dir, ignore_patterns):
                dir_names[:] = []
                continue

            # Saring subdirektori yang diabaikan sebelum ditelusuri lebih dalam
            dir_names[:] = [
                d
                for d in dir_names
                if not self._should_ignore(f"{rel_dir}/{d}" if rel_dir != "." else d, ignore_patterns)
            ]

            for d_name in dir_names:
                d_full = current_path / d_name
                d_rel = d_full.relative_to(root_path).as_posix()
                stat_res = d_full.stat()
                entries[d_rel] = VirtualFileEntry(
                    rel_path=d_rel,
                    is_dir=True,
                    full_ref=str(d_full),
                    size=0,
                    mtime=stat_res.st_mtime,
                )

            for f_name in file_names:
                f_full = current_path / f_name
                f_rel = f_full.relative_to(root_path).as_posix()
                if self._should_ignore(f_rel, ignore_patterns):
                    continue
                stat_res = f_full.stat()
                entries[f_rel] = VirtualFileEntry(
                    rel_path=f_rel,
                    is_dir=False,
                    full_ref=str(f_full),
                    size=stat_res.st_size,
                    mtime=stat_res.st_mtime,
                )

        return entries

    def _are_files_equal(
        self,
        src_entry: VirtualFileEntry,
        dst_entry: VirtualFileEntry,
        preprocessor: LinePreProcessor | None,
    ) -> bool:
        """Membandingkan dua berkas secara cepat via ukuran + SHA-256 atau filter teks."""
        if preprocessor is not None and preprocessor.has_active_filters():
            try:
                src_text = self.read_virtual_bytes(src_entry.full_ref).decode("utf-8")
                dst_text = self.read_virtual_bytes(dst_entry.full_ref).decode("utf-8")
                src_norm = preprocessor.normalize_lines(preprocessor.split_lines(src_text))
                dst_norm = preprocessor.normalize_lines(preprocessor.split_lines(dst_text))
                return src_norm == dst_norm
            except UnicodeDecodeError:
                pass

        if src_entry.size != dst_entry.size:
            return False

        src_hash = hashlib.sha256(self.read_virtual_bytes(src_entry.full_ref)).hexdigest()
        dst_hash = hashlib.sha256(self.read_virtual_bytes(dst_entry.full_ref)).hexdigest()
        return src_hash == dst_hash

    def scan(
        self,
        source_root: str,
        target_root: str,
        filter_config: FilterConfig | None = None,
        ignore_patterns: list[str] | None = None,
        progress_callback: Callable[[int, str], None] | None = None,
    ) -> FolderEntryNode:
        """Memindai Source (kiri, read-only) vs Target (kanan, modifiable) dan membangun pohon FolderEntryNode."""
        patterns = list(self.DEFAULT_IGNORE_PATTERNS)
        if ignore_patterns:
            patterns.extend(ignore_patterns)

        preprocessor = LinePreProcessor(filter_config) if filter_config else None
        src_entries = self._collect_entries(source_root, patterns)
        dst_entries = self._collect_entries(target_root, patterns)

        all_rel_paths = sorted(set(src_entries.keys()) | set(dst_entries.keys()))
        total = max(1, len(all_rel_paths))

        is_virtual = self.is_archive_path(source_root) or self.is_archive_path(target_root)
        root_node = FolderEntryNode(
            relative_path="",
            name=f"{Path(source_root).name} ↔ {Path(target_root).name}",
            is_dir=True,
            status=FileCompareStatus.FOLDER,
            source_full_path=str(Path(source_root).resolve()),
            target_full_path=str(Path(target_root).resolve()),
            is_virtual_archive=is_virtual,
        )

        dir_nodes: dict[str, FolderEntryNode] = {"": root_node}

        def ensure_parent_dirs(rel_path: str) -> FolderEntryNode:
            parent_rel = Path(rel_path).parent.as_posix()
            if parent_rel == ".":
                return root_node
            if parent_rel in dir_nodes:
                return dir_nodes[parent_rel]
            grandparent = ensure_parent_dirs(parent_rel)
            s_dir = src_entries.get(parent_rel)
            t_dir = dst_entries.get(parent_rel)
            node = FolderEntryNode(
                relative_path=parent_rel,
                name=Path(parent_rel).name,
                is_dir=True,
                status=FileCompareStatus.FOLDER,
                source_full_path=s_dir.full_ref if s_dir else None,
                target_full_path=t_dir.full_ref if t_dir else None,
                is_virtual_archive=is_virtual,
            )
            dir_nodes[parent_rel] = node
            grandparent.children.append(node)
            return node

        for idx, rel_path in enumerate(all_rel_paths, start=1):
            if progress_callback is not None:
                progress_callback(int((idx / total) * 100), rel_path)

            s_item = src_entries.get(rel_path)
            t_item = dst_entries.get(rel_path)
            is_dir = (s_item.is_dir if s_item else False) or (t_item.is_dir if t_item else False)

            if is_dir:
                ensure_parent_dirs(rel_path)
                if rel_path not in dir_nodes:
                    parent = ensure_parent_dirs(rel_path)
                    d_node = FolderEntryNode(
                        relative_path=rel_path,
                        name=Path(rel_path).name,
                        is_dir=True,
                        status=FileCompareStatus.FOLDER,
                        source_full_path=s_item.full_ref if s_item else None,
                        target_full_path=t_item.full_ref if t_item else None,
                        is_virtual_archive=is_virtual,
                    )
                    dir_nodes[rel_path] = d_node
                    parent.children.append(d_node)
                continue

            if s_item is not None and t_item is None:
                status = FileCompareStatus.REMOVED
            elif s_item is None and t_item is not None:
                status = FileCompareStatus.INSERTED
            elif s_item is not None and t_item is not None:
                equal = self._are_files_equal(s_item, t_item, preprocessor)
                status = FileCompareStatus.UNCHANGED if equal else FileCompareStatus.CHANGED
            else:
                continue

            parent = ensure_parent_dirs(rel_path)
            leaf = FolderEntryNode(
                relative_path=rel_path,
                name=Path(rel_path).name,
                is_dir=False,
                status=status,
                source_full_path=s_item.full_ref if s_item else None,
                target_full_path=t_item.full_ref if t_item else None,
                source_size=s_item.size if s_item else None,
                target_size=t_item.size if t_item else None,
                source_mtime=s_item.mtime if s_item else None,
                target_mtime=t_item.mtime if t_item else None,
                is_virtual_archive=is_virtual,
            )
            parent.children.append(leaf)

        return root_node


class OneWayFolderSynchronizer:
    """Sinkronisasi satu arah ketat: HANYA panel Target yang boleh dimodifikasi; Source READ-ONLY."""

    def __init__(self, source_root: str | Path, target_root: str | Path) -> None:
        self.source_root = Path(source_root).resolve()
        self.target_root = Path(target_root).resolve()

        if FolderScanner.is_archive_path(self.target_root):
            raise PermissionError(
                f"Panel Target berupa arsip read-only ({self.target_root.name}) dan tidak dapat dimodifikasi."
            )
        if not self.target_root.is_dir():
            raise NotADirectoryError(f"Direktori Target tidak valid: {self.target_root}")

    def _resolve_safe_target_destination(self, relative_path: str) -> Path:
        """Memastikan seluruh operasi tulis/hapus mutlak berada di dalam self.target_root."""
        clean_rel = relative_path.strip("/\\")
        if not clean_rel:
            raise PermissionError("Dilarang menimpa atau menghapus direktori akar Target.")

        candidate = (self.target_root / clean_rel).resolve()
        try:
            candidate.relative_to(self.target_root)
        except ValueError as exc:
            raise PermissionError(
                f"Pelanggaran batas keamanan: path '{candidate}' berada di luar Target '{self.target_root}'."
            ) from exc

        # Jaminan eksplisit bahwa source_root tidak pernah disentuh
        if candidate == self.source_root or self.source_root in candidate.parents:
            raise PermissionError("Panel Source bersifat strictly READ-ONLY dan tidak boleh dimodifikasi.")

        return candidate

    def sync_item_to_target(self, node: FolderEntryNode, delete_extra_in_target: bool = False) -> str:
        """Menyelaraskan satu simpul berkas/folder ke dalam Target (Source tetap tidak disentuh)."""
        if node.is_dir:
            dest_dir = self._resolve_safe_target_destination(node.relative_path)
            is_target_only_dir = node.status == FileCompareStatus.INSERTED or (
                node.source_full_path is None and node.target_full_path is not None
            )
            if is_target_only_dir and delete_extra_in_target and dest_dir.exists():
                shutil.rmtree(dest_dir)
                return f"[DELETED DIR IN TARGET] {node.relative_path}"
            if not dest_dir.exists() and node.source_full_path is not None:
                dest_dir.mkdir(parents=True, exist_ok=True)
                return f"[CREATED DIR IN TARGET] {node.relative_path}"
            return f"[SKIPPED DIR] {node.relative_path}"

        dest_file = self._resolve_safe_target_destination(node.relative_path)

        if node.status in (FileCompareStatus.REMOVED, FileCompareStatus.CHANGED):
            if node.source_full_path is None:
                raise FileNotFoundError(f"Sumber baca dari Source tidak tersedia untuk: {node.relative_path}")
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            raw_bytes = FolderScanner.read_virtual_bytes(node.source_full_path)
            dest_file.write_bytes(raw_bytes)
            action = "COPIED NEW" if node.status == FileCompareStatus.REMOVED else "UPDATED"
            return f"[{action} -> TARGET] {node.relative_path}"

        if node.status == FileCompareStatus.INSERTED and delete_extra_in_target:
            if dest_file.exists():
                dest_file.unlink()
                return f"[DELETED EXTRA IN TARGET] {node.relative_path}"

        return f"[UNCHANGED / SKIPPED] {node.relative_path}"

    def synchronize_tree(
        self,
        root_node: FolderEntryNode,
        delete_extra_in_target: bool = False,
    ) -> list[str]:
        """Menjalankan sinkronisasi satu arah dari Source (read-only) ke Target untuk seluruh pohon."""
        logs: list[str] = []

        def _walk(node: FolderEntryNode) -> None:
            if node.relative_path:
                if not node.is_dir:
                    if node.status in (FileCompareStatus.REMOVED, FileCompareStatus.CHANGED) or (
                        node.status == FileCompareStatus.INSERTED and delete_extra_in_target
                    ):
                        logs.append(self.sync_item_to_target(node, delete_extra_in_target=delete_extra_in_target))
                elif node.source_full_path is not None and node.target_full_path is None:
                    logs.append(self.sync_item_to_target(node, delete_extra_in_target=delete_extra_in_target))

            for child in node.children:
                _walk(child)

            if (
                node.relative_path
                and node.is_dir
                and delete_extra_in_target
                and node.source_full_path is None
                and node.target_full_path is not None
            ):
                dest_dir = self._resolve_safe_target_destination(node.relative_path)
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                    logs.append(f"[DELETED EXTRA DIR IN TARGET] {node.relative_path}")

        _walk(root_node)
        return logs