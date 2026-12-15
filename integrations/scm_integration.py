"""Integrasi sistem kontrol versi (Git, SVN, Perforce, Mercurial, TFS) secara aman tanpa shell=True."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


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


class ScmClient:
    """Klien lintas-SCM untuk membaca revisi lokal dan mengonfigurasi alat diff/merge."""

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

    def _run_command(self, args: list[str], cwd: Path) -> str:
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
            timeout=20,
        )
        if completed.returncode != 0:
            err_msg = completed.stderr.strip() or completed.stdout.strip() or "Perintah SCM gagal."
            raise RuntimeError(err_msg)
        return completed.stdout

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