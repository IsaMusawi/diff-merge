"""Integrasi sistem kontrol versi (Git, SVN, Perforce, Mercurial, TFS) secara aman tanpa shell=True."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import os
import stat
import sys
import time
from typing import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


class ScmType(str, Enum):
    """Jenis sistem kontrol versi yang didukung PyMerge Studio."""

    GIT = "git"
    SVN = "svn"
    PERFORCE = "perforce"
    MERCURIAL = "mercurial"
    TFS = "tfs"


@dataclass(slots=True)
class ScmRevisionInfo:
    """Hasil pengambilan konten revisi historis dari repositori lokal."""

    scm_type: ScmType
    revision_label: str
    file_path: str
    content: str


@dataclass(slots=True)
class GitTargetSpec:
    """Hasil parsing URL repositori Git (lokal, GitHub, GitLab, Bitbucket, Azure DevOps, dll.)."""

    raw_url: str
    repo_url: str
    branch: str | None = None
    subpath: str | None = None


@dataclass(slots=True)
class LocalGitInfo:
    """Informasi repositori Git lokal yang dibaca dari folder .git."""

    repo_root: Path
    current_branch: str
    branches: list[str]
    remote_url: str | None = None


class ScmClient:
    """Klien lintas-SCM untuk membaca revisi lokal, URL Git remote, dan mengonfigurasi alat diff/merge."""

    EXECUTABLE_MAP: dict[ScmType, list[str]] = {
        ScmType.GIT: ["git"],
        ScmType.SVN: ["svn"],
        ScmType.PERFORCE: ["p4"],
        ScmType.MERCURIAL: ["hg"],
        ScmType.TFS: ["tf", "tf.exe"],
    }

    def detect_scm(self, target_path: str | Path) -> ScmType | None:
        """Mendeteksi SCM aktif berdasarkan direktori induk file/folder."""
        path = Path(target_path).resolve()
        search_dir = path if path.is_dir() else path.parent

        for current in [search_dir, *search_dir.parents]:
            if (current / ".git").exists():
                return ScmType.GIT
            if (current / ".svn").exists():
                return ScmType.SVN
            if (current / ".hg").exists():
                return ScmType.MERCURIAL
            if (current / "$tf").exists() or (current / ".tf").exists():
                return ScmType.TFS
        if shutil.which("p4") is not None:
            return ScmType.PERFORCE
        return None

    def is_tool_available(self, scm_type: ScmType) -> bool:
        """Memeriksa apakah biner CLI SCM tersedia di PATH sistem."""
        return any(shutil.which(cmd) is not None for cmd in self.EXECUTABLE_MAP[scm_type])

    def _run_command(self, args: list[str], cwd: Path, timeout: int = 20) -> str:
        """Menjalankan proses eksternal secara aman tanpa shell=True."""
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
            timeout=timeout,
        )
        if completed.returncode != 0:
            err_msg = completed.stderr.strip() or completed.stdout.strip() or "Perintah SCM gagal."
            raise RuntimeError(err_msg)
        return completed.stdout

    @staticmethod
    def is_git_url(value: str) -> bool:
        """Mendeteksi apakah string adalah URL Git (HTTPS, SSH, GitHub, GitLab, Git perusahaan)."""
        v = value.strip()
        if not v:
            return False
        if re.match(r"^(https?://|ssh://|git://|git@[\w.-]+:)", v, flags=re.IGNORECASE):
            return True
        if v.lower().endswith(".git"):
            return True
        return False

    @staticmethod
    def parse_git_url(raw_url: str, explicit_branch: str | None = None) -> GitTargetSpec:
        """Memisahkan URL repositori Git menjadi (repo_url, branch, subpath)."""
        cleaned = raw_url.strip()

        # 1. Format SSH pendek: git@github.com:org/repo.git (opsional #branch di akhir)
        if cleaned.startswith("git@"):
            branch = explicit_branch
            repo_part = cleaned
            if "#" in cleaned:
                repo_part, hash_branch = cleaned.split("#", 1)
                branch = branch or hash_branch.strip() or None
            return GitTargetSpec(raw_url=raw_url, repo_url=repo_part, branch=branch, subpath=None)

        parsed = urlparse(cleaned)
        path = parsed.path.rstrip("/")
        branch: str | None = explicit_branch
        subpath: str | None = None
        repo_path = path

        # Fragment #branch (misal: https://git.perusahaan.com/team/repo.git#develop)
        if parsed.fragment and not branch:
            branch = unquote(parsed.fragment).strip() or None

        # 2. Pola GitLab / GitLab Self-Hosted: /group/repo/-/tree/<branch>/<subpath>
        m_gitlab = re.match(r"^(?P<repo>.+?)/-/(?:tree|blob)/(?P<branch>[^/]+)(?:/(?P<subpath>.+))?$", path)
        if m_gitlab:
            repo_path = m_gitlab.group("repo")
            branch = branch or unquote(m_gitlab.group("branch"))
            subpath = unquote(m_gitlab.group("subpath")) if m_gitlab.group("subpath") else None
        else:
            # 3. Pola GitHub / GitHub Enterprise: /org/repo/tree/<branch>/<subpath>
            m_github = re.match(r"^(?P<repo>/[^/]+/[^/]+)/(?:tree|blob)/(?P<branch>[^/]+)(?:/(?P<subpath>.+))?$", path)
            if m_github:
                repo_path = m_github.group("repo")
                branch = branch or unquote(m_github.group("branch"))
                subpath = unquote(m_github.group("subpath")) if m_github.group("subpath") else None
            else:
                # 4. Pola Bitbucket: /projects/PRJ/repos/repo/browse atau /workspace/repo/src/<branch>/<subpath>
                m_bb = re.match(r"^(?P<repo>/[^/]+/[^/]+)/src/(?P<branch>[^/]+)(?:/(?P<subpath>.+))?$", path)
                if m_bb:
                    repo_path = m_bb.group("repo")
                    branch = branch or unquote(m_bb.group("branch"))
                    subpath = unquote(m_bb.group("subpath")) if m_bb.group("subpath") else None

        # 5. Pola Azure DevOps: ?version=GB<branch>&path=/<subpath>
        qs = parse_qs(parsed.query)
        if "version" in qs and qs["version"]:
            ver = qs["version"][0]
            if ver.startswith("GB") and len(ver) > 2 and not branch:
                branch = ver[2:]
        if "path" in qs and qs["path"] and not subpath:
            p = qs["path"][0].lstrip("/")
            subpath = p or None

        base_repo_url = f"{parsed.scheme}://{parsed.netloc}{repo_path}"
        return GitTargetSpec(
            raw_url=raw_url,
            repo_url=base_repo_url,
            branch=branch,
            subpath=subpath,
        )

    def get_local_git_info(self, target_path: str | Path) -> LocalGitInfo:
        """Membaca informasi repositori Git lokal (.git): root, branch aktif, daftar branch, dan remote."""
        if not self.is_tool_available(ScmType.GIT):
            raise RuntimeError("Git CLI tidak ditemukan di PATH sistem.")

        path = Path(target_path).resolve()
        cwd = path if path.is_dir() else path.parent

        repo_root_str = self._run_command(["git", "rev-parse", "--show-toplevel"], cwd=cwd).strip()
        repo_root = Path(repo_root_str).resolve()

        # Branch aktif saat ini
        current_branch = self._run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root).strip()

        # Daftar seluruh branch lokal & remote
        raw_branches = self._run_command(
            ["git", "branch", "-a", "--format=%(refname:short)"],
            cwd=repo_root,
        )
        branches = [line.strip() for line in raw_branches.splitlines() if line.strip() and "->" not in line]

        # URL remote 'origin' jika ada
        remote_url: str | None = None
        try:
            remote_url = self._run_command(["git", "remote", "get-url", "origin"], cwd=repo_root).strip() or None
        except RuntimeError:
            remote_url = None

        return LocalGitInfo(
            repo_root=repo_root,
            current_branch=current_branch,
            branches=branches,
            remote_url=remote_url,
        )

    @staticmethod
    def _root_from_module_path(file_path: Path) -> Path:
        """Menarik path root PyMerge Studio dari lokasi file modul (.py atau .pyd)."""
        p = file_path.resolve()
        if p.name.lower() in ("launch.py", "main.py"):
            return p.parent.parent if p.parent.name.lower() == "src" else p.parent

        parent = p.parent
        if parent.name.lower() == "integrations":
            parent = parent.parent
        if parent.name.lower() == "src":
            parent = parent.parent
        return parent

    def get_app_root_dir(self) -> Path:
        """Mendeteksi folder root aktual tempat PyMerge Studio berada (aman untuk .py, Nuitka .pyd, & exe)."""
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent

        # Prioritas 1: __main__ (launch.py / main.py) di root PyMerge Studio
        main_mod = sys.modules.get("__main__")
        main_file = getattr(main_mod, "__file__", None)
        if main_file:
            main_path = Path(main_file)
            if main_path.exists():
                return self._root_from_module_path(main_path)

        # Prioritas 2: __spec__.origin (menunjuk file .pyd/.py asli di disk, aman dari compile-time __file__ Nuitka)
        mod = sys.modules.get(self.__class__.__module__)
        spec = getattr(mod, "__spec__", None)
        origin = getattr(spec, "origin", None)
        if origin and origin not in ("built-in", "frozen"):
            origin_path = Path(origin)
            if origin_path.exists():
                return self._root_from_module_path(origin_path)

        # Fallback terakhir
        return self._root_from_module_path(Path(__file__))

    def get_temp_root(self) -> Path:
        """Mengembalikan direktori temp di dalam folder PyMerge Studio (fallback ke temp OS jika read-only)."""
        local_temp = self.get_app_root_dir() / "temp"
        try:
            local_temp.mkdir(parents=True, exist_ok=True)
            return local_temp
        except OSError:
            fallback = Path(tempfile.gettempdir()) / "pymerge_temp"
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback

    @staticmethod
    def cleanup_temp_dir(target_dir: Path | None) -> None:
        """Menghapus folder temp beserta file read-only .git/objects/pack/* di Windows."""
        if not target_dir or not target_dir.exists() or not target_dir.is_dir():
            return

        def _remove_readonly(func: Callable[..., object], path: str, _exc: object) -> None:
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except OSError:
                pass

        if sys.version_info >= (3, 12):
            shutil.rmtree(target_dir, onexc=_remove_readonly)
        else:
            shutil.rmtree(target_dir, onerror=_remove_readonly)

    def cleanup_stale_temp_dirs(self, max_age_hours: float = 24.0) -> int:
        """Membersihkan sisa folder clone Git lama (akibat crash/force close) tanpa mengganggu sesi aktif."""
        temp_root = self.get_temp_root()
        cutoff = time.time() - (max_age_hours * 3600.0)
        removed = 0
        for entry in temp_root.iterdir():
            if not entry.is_dir():
                continue
            if not entry.name.startswith(("g_", "pymerge_git_")):
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    self.cleanup_temp_dir(entry)
                    removed += 1
            except OSError:
                continue
        return removed

    def clone_remote_to_temp(
        self,
        repo_url: str,
        branch: str | None = None,
        dest_root: Path | None = None,
        timeout: int = 180,
    ) -> tuple[Path, GitTargetSpec]:
        """Melakukan shallow clone (--depth 1) repositori remote ke <pymerge_root>/temp/g_*."""
        if not self.is_tool_available(ScmType.GIT):
            raise RuntimeError("Git CLI tidak ditemukan di PATH sistem.")

        spec = self.parse_git_url(repo_url, explicit_branch=branch)
        base_temp = dest_root if dest_root is not None else self.get_temp_root()
        base_temp.mkdir(parents=True, exist_ok=True)

        try:
            target_dir = Path(tempfile.mkdtemp(prefix="g_", dir=str(base_temp)))
        except OSError:
            # Fallback jika dest_root bawaan berada di lokasi read-only
            if dest_root is not None:
                raise
            fallback = Path(tempfile.gettempdir()) / "pymerge_temp"
            fallback.mkdir(parents=True, exist_ok=True)
            target_dir = Path(tempfile.mkdtemp(prefix="g_", dir=str(fallback)))

        cmd = ["git", "-c", "core.longpaths=true", "clone", "--depth", "1", "--single-branch"]
        if spec.branch:
            cmd.extend(["--branch", spec.branch])
        cmd.extend([spec.repo_url, str(target_dir)])

        try:
            self._run_command(cmd, cwd=target_dir.parent, timeout=timeout)
        except Exception:
            self.cleanup_temp_dir(target_dir)
            raise

        resolved_target = target_dir / spec.subpath if spec.subpath else target_dir
        return resolved_target, spec

    def get_file_at_revision(
        self,
        file_path: str | Path,
        revision: str = "HEAD",
        scm_type: ScmType | None = None,
    ) -> ScmRevisionInfo:
        """Mengambil isi file pada revisi tertentu (misal HEAD, PREV, #have, dll.)."""
        path = Path(file_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"File tidak ditemukan: {path}")

        detected = scm_type or self.detect_scm(path)
        if detected is None:
            raise RuntimeError(f"Tidak dapat mendeteksi repositori SCM untuk: {path}")

        if not self.is_tool_available(detected):
            raise RuntimeError(f"CLI untuk {detected.value.upper()} tidak ditemukan di PATH sistem.")

        cwd = path.parent
        if detected == ScmType.GIT:
            repo_root_str = self._run_command(["git", "rev-parse", "--show-toplevel"], cwd=cwd).strip()
            repo_root = Path(repo_root_str).resolve()
            rel_posix = path.relative_to(repo_root).as_posix()
            spec = f"{revision}:{rel_posix}"
            content = self._run_command(["git", "show", spec], cwd=repo_root)
            return ScmRevisionInfo(ScmType.GIT, revision, str(path), content)

        if detected == ScmType.SVN:
            rev_arg = "BASE" if revision == "HEAD" else revision
            content = self._run_command(["svn", "cat", "-r", rev_arg, path.name], cwd=cwd)
            return ScmRevisionInfo(ScmType.SVN, rev_arg, str(path), content)

        if detected == ScmType.MERCURIAL:
            rev_arg = "." if revision == "HEAD" else revision
            content = self._run_command(["hg", "cat", "-r", rev_arg, path.name], cwd=cwd)
            return ScmRevisionInfo(ScmType.MERCURIAL, rev_arg, str(path), content)

        if detected == ScmType.PERFORCE:
            rev_suffix = "#have" if revision == "HEAD" else f"#{revision.lstrip('#')}"
            content = self._run_command(["p4", "print", "-q", f"{path.name}{rev_suffix}"], cwd=cwd)
            return ScmRevisionInfo(ScmType.PERFORCE, rev_suffix, str(path), content)

        if detected == ScmType.TFS:
            tf_cmd = "tf.exe" if shutil.which("tf.exe") else "tf"
            ver_spec = "T" if revision == "HEAD" else revision
            content = self._run_command(
                [tf_cmd, "view", path.name, f"/version:{ver_spec}", "/console"],
                cwd=cwd,
            )
            return ScmRevisionInfo(ScmType.TFS, ver_spec, str(path), content)

        raise RuntimeError(f"SCM tidak didukung: {detected}")

    def configure_git_global(self, python_executable: str, main_script_path: str | Path) -> list[str]:
        """Mendaftarkan PyMerge Studio sebagai git difftool & mergetool secara global."""
        if not self.is_tool_available(ScmType.GIT):
            raise RuntimeError("Git CLI tidak terinstal atau tidak ada dalam PATH.")

        script = str(Path(main_script_path).resolve())
        diff_cmd = f'"{python_executable}" "{script}" --diff "$LOCAL" "$REMOTE"'
        merge_cmd = f'"{python_executable}" "{script}" --merge "$LOCAL" "$BASE" "$REMOTE" -o "$MERGED"'

        commands = [
            ["git", "config", "--global", "diff.tool", "pymerge"],
            ["git", "config", "--global", "difftool.pymerge.cmd", diff_cmd],
            ["git", "config", "--global", "difftool.prompt", "false"],
            ["git", "config", "--global", "merge.tool", "pymerge"],
            ["git", "config", "--global", "mergetool.pymerge.cmd", merge_cmd],
            ["git", "config", "--global", "mergetool.trustExitCode", "true"],
        ]
        cwd = Path.home()
        executed: list[str] = []
        for cmd in commands:
            self._run_command(cmd, cwd=cwd)
            executed.append(" ".join(cmd))
        return executed