"""All-in-one Builder: Kompilasi Nuitka (.pyd/.so) + Bundel Python Runtime & Library + Launcher (.bat/.sh) -> ZIP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
BUILD_DIR = ROOT_DIR / "build"
DIST_DIR = ROOT_DIR / "dist"
APP_TEMP_DIR = ROOT_DIR / "temp"

TARGET_PACKAGES: tuple[str, ...] = (
    "core",
    "integrations",
    "parsers",
    "reports",
    "ui",
)

KEEP_AS_PY: set[str] = {"__init__.py", "__main__.py"}
PRESERVED_BUILD_NAMES: set[str] = {".venv", "venv"}

# Pengecualian untuk folder src/, build/, dan artefak aplikasi (termasuk temp/ hasil clone Git)
APP_EXCLUDED_NAMES: set[str] = {
    "__pycache__",
    ".git",
    ".pytest_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "temp",
}

# Pengecualian khusus di dalam python_runtime/ agar tidak menghapus subdirektori library
# pihak ketiga yang kebetulan bernama "temp"
RUNTIME_EXCLUDED_NAMES: set[str] = {
    "__pycache__",
    ".git",
    ".pytest_cache",
    ".mypy_cache",
}

EXCLUDED_SUFFIXES: set[str] = {".pyc", ".pyo", ".log", ".tmp", ".obj", ".ilk", ".exp", ".pdb"}
TEMP_CLONE_PREFIXES: tuple[str, ...] = ("g_", "pymerge_git_")
ABI_TAG_RE = re.compile(r"\.(?:cp|cpython-)(\d{2,3})(?:-|\.)")

START_BAT_CONTENT = """@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PY_EXE=%~dp0python_runtime\\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] Folder python_runtime\\python.exe tidak ditemukan.
    pause
    exit /b 1
)

set "PYTHONNOUSERSITE=1"
set "PYTHONPATH=%~dp0;%~dp0python_runtime\\Lib\\site-packages"
set "PATH=%~dp0python_runtime;%~dp0python_runtime\\Lib\\site-packages\\PyQt6\\Qt6\\bin;%PATH%"

"%PY_EXE%" "%~dp0launch.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo [ERROR] PyMerge Studio keluar dengan kode %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
"""

START_SH_CONTENT = """#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY_BIN="$SCRIPT_DIR/python_runtime/bin/python3"
if [[ ! -x "$PY_BIN" ]]; then
  echo "[ERROR] python_runtime/bin/python3 tidak ditemukan." >&2
  exit 1
fi

export PYTHONNOUSERSITE=1
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"

exec "$PY_BIN" "$SCRIPT_DIR/launch.py" "$@"
"""

LAUNCH_PY_CONTENT = """from __future__ import annotations

import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
os.chdir(APP_ROOT)

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def verify_binary_modules() -> None:
    import src.core.diff_engine as diff_mod
    import src.integrations.database as db_mod
    import src.parsers.document_parser as doc_mod
    import src.reports.report_exporter as rep_mod
    import src.ui.main_window as ui_mod

    for mod in (diff_mod, db_mod, doc_mod, rep_mod, ui_mod):
        # 1. Modul hasil kompilasi Nuitka selalu memiliki atribut __compiled__
        if hasattr(mod, "__compiled__"):
            continue

        # 2. Fallback: cek lokasi asli dari import spec (origin)
        spec = getattr(mod, "__spec__", None)
        origin = str(getattr(spec, "origin", "")) if spec else ""
        if origin.endswith((".pyd", ".so")):
            continue

        raise RuntimeError(
            f"Modul {mod.__name__} tidak termuat sebagai biner .pyd/.so "
            f"(origin={origin!r}, __file__={getattr(mod, '__file__', None)!r})"
        )


def main(argv: list[str] | None = None) -> int:
    verify_binary_modules()
    import main as app_entry

    return app_entry.main(argv if argv is not None else sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
"""

ISOLATION_GUARD = """# --- AUTO-GENERATED RUNTIME ISOLATION GUARD ---
import sys as _sys
from pathlib import Path as _Path

_BUILD_ROOT = _Path(__file__).resolve().parent
if str(_BUILD_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_BUILD_ROOT))
# ----------------------------------------------
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _remove_readonly(func: Callable[..., object], path: str, _exc: object) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rmtree_robust(target: Path) -> None:
    """Menghapus direktori beserta file read-only tanpa menelan PermissionError (file terkunci)."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=_remove_readonly)
    else:
        shutil.rmtree(target, onerror=_remove_readonly)


def clean_build_dir(build_dir: Path) -> int:
    """Membersihkan seluruh isi build/ kecuali .venv/venv agar tidak ada paket, .pyd, atau temp/ lama tersisa."""
    build_dir.mkdir(parents=True, exist_ok=True)
    removed = 0
    for entry in build_dir.iterdir():
        if entry.name in PRESERVED_BUILD_NAMES:
            continue
        if entry.is_dir() and not entry.is_symlink():
            _rmtree_robust(entry)
        else:
            if not entry.is_symlink():
                os.chmod(entry, stat.S_IWRITE)
            entry.unlink()
        removed += 1
    return removed


def cleanup_app_temp_dir(temp_root: Path) -> int:
    """Membersihkan subfolder clone Git sementara (g_* / pymerge_git_*) di <root_pymerge>/temp/."""
    if not temp_root.is_dir():
        return 0
    removed = 0
    for entry in temp_root.iterdir():
        if not entry.is_dir() or entry.is_symlink():
            continue
        if not entry.name.startswith(TEMP_CLONE_PREFIXES):
            continue
        _rmtree_robust(entry)
        removed += 1
    return removed


def _is_excluded_app_path(rel_path: Path) -> bool:
    if any(part in APP_EXCLUDED_NAMES for part in rel_path.parts):
        return True
    suffix = rel_path.suffix.lower()
    if suffix in EXCLUDED_SUFFIXES or suffix == ".exe":
        return True
    return False


def _is_excluded_stage_path(rel_path: Path) -> bool:
    if not rel_path.parts:
        return True
    # Pastikan folder temp/ di root distribusi tidak pernah ikut dikemas ke ZIP
    if rel_path.parts[0] == "temp":
        return True
    in_runtime = rel_path.parts[0] == "python_runtime"
    excluded_names = RUNTIME_EXCLUDED_NAMES if in_runtime else APP_EXCLUDED_NAMES
    if any(part in excluded_names for part in rel_path.parts):
        return True
    suffix = rel_path.suffix.lower()
    if suffix in EXCLUDED_SUFFIXES:
        return True
    if not in_runtime and suffix == ".exe":
        return True
    return False


def _iter_stage_files(stage_dir: Path) -> Iterator[Path]:
    for item in sorted(stage_dir.rglob("*")):
        if item.is_dir():
            continue
        rel = item.relative_to(stage_dir)
        if _is_excluded_stage_path(rel):
            continue
        yield item


def _binary_module_stem(path: Path) -> str | None:
    if path.suffix.lower() not in {".pyd", ".so"}:
        return None
    return path.name.split(".", 1)[0]


def _sweep_build_junk(pkg_dst: Path) -> None:
    """Menghapus artefak sementara (.obj/.pdb/.pyc/temp/__pycache__) yang tersisa di folder paket build."""
    for entry in sorted(pkg_dst.rglob("*"), reverse=True):
        rel = entry.relative_to(pkg_dst)
        if entry.is_dir():
            if entry.name in APP_EXCLUDED_NAMES:
                _rmtree_robust(entry)
        elif _is_excluded_app_path(rel):
            if not entry.is_symlink():
                os.chmod(entry, stat.S_IWRITE)
            entry.unlink()


def _copytree_ignore_app(directory: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    dir_path = Path(directory)
    for name in names:
        if name in APP_EXCLUDED_NAMES:
            ignored.add(name)
            continue
        full = dir_path / name
        if full.is_file():
            suffix = full.suffix.lower()
            if suffix in EXCLUDED_SUFFIXES or suffix == ".exe":
                ignored.add(name)
    return ignored


def validate_build_matches_src(src_dir: Path, build_dir: Path) -> list[Path]:
    """Memastikan biner .pyd/.so di build/ identik dengan modul .py di src/, tanpa biner yatim atau ABI salah."""
    expected_abi = f"{sys.version_info.major}{sys.version_info.minor}"
    stale_bins: list[str] = []
    missing_bins: list[str] = []
    unexpected_py: list[str] = []
    abi_mismatch: list[str] = []
    valid_binaries: list[Path] = []

    for pkg in TARGET_PACKAGES:
        src_pkg = src_dir / pkg
        bld_pkg = build_dir / pkg
        if not src_pkg.is_dir():
            raise FileNotFoundError(f"Direktori paket sumber hilang: {src_pkg}")
        if not bld_pkg.is_dir():
            raise FileNotFoundError(f"Folder build paket hilang: {bld_pkg}")

        expected: set[tuple[Path, str]] = set()
        for p in src_pkg.rglob("*.py"):
            rel = p.relative_to(src_pkg)
            if _is_excluded_app_path(rel) or p.name in KEEP_AS_PY:
                continue
            expected.add((rel.parent, p.stem))

        actual: dict[tuple[Path, str], list[Path]] = {}
        for item in bld_pkg.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(bld_pkg)
            if _is_excluded_app_path(rel):
                continue

            if item.suffix.lower() == ".py" and item.name not in KEEP_AS_PY:
                unexpected_py.append(str(Path(pkg) / rel))
                continue

            stem = _binary_module_stem(item)
            if stem is None:
                continue

            abi_match = ABI_TAG_RE.search(item.name)
            if abi_match and abi_match.group(1) != expected_abi:
                abi_mismatch.append(str(Path(pkg) / rel))

            key = (rel.parent, stem)
            actual.setdefault(key, []).append(item)

        for key, paths in actual.items():
            if key not in expected:
                for path in paths:
                    stale_bins.append(str(path.relative_to(build_dir)))
            else:
                valid_binaries.extend(paths)

        for key in expected:
            if key not in actual:
                missing_bins.append(str(Path(pkg) / key[0] / f"{key[1]}.py"))

    issues: list[str] = []
    if stale_bins:
        issues.append(f"Biner yatim (sumber .py dihapus): {stale_bins}")
    if missing_bins:
        issues.append(f"Modul belum terkompilasi: {missing_bins}")
    if unexpected_py:
        issues.append(f"File .py bisnis ditemukan di build/: {unexpected_py}")
    if abi_mismatch:
        issues.append(
            f"ABI .pyd/.so tidak cocok dengan Python {sys.version_info.major}.{sys.version_info.minor}: {abi_mismatch}"
        )

    if issues:
        raise RuntimeError("build/ tidak sinkron dengan src/. " + " | ".join(issues))

    return sorted(valid_binaries)


def ensure_nuitka() -> None:
    try:
        import nuitka  # noqa: F401
    except ImportError:
        print("[SETUP] Nuitka belum terinstal di environment ini. Menginstal nuitka, ordered-set, zstandard...")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "nuitka", "ordered-set", "zstandard"],
            check=True,
        )


def compile_packages_with_nuitka(src_dir: Path, build_dir: Path, mingw64: bool) -> int:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Direktori src/ tidak ditemukan: {src_dir}")

    cleaned_count = clean_build_dir(build_dir)
    if cleaned_count:
        print(f"[CLEAN] Menghapus {cleaned_count} entri lama di {build_dir} (kecuali .venv/venv).")

    compiled_count = 0

    for pkg in TARGET_PACKAGES:
        pkg_src = src_dir / pkg
        pkg_dst = build_dir / pkg
        if not pkg_src.is_dir():
            raise FileNotFoundError(f"Paket '{pkg}' tidak ditemukan di {pkg_src}")
        pkg_dst.mkdir(parents=True, exist_ok=True)

        for src_item in sorted(pkg_src.rglob("*")):
            if src_item.is_dir():
                continue
            rel = src_item.relative_to(pkg_src)
            if _is_excluded_app_path(rel):
                continue

            dst_item = pkg_dst / rel
            dst_item.parent.mkdir(parents=True, exist_ok=True)

            if src_item.name in KEEP_AS_PY or src_item.suffix.lower() != ".py":
                shutil.copy2(src_item, dst_item)
                continue

            cmd = [
                sys.executable,
                "-m",
                "nuitka",
                "--module",
                f"--output-dir={dst_item.parent}",
                "--remove-output",
                "--no-pyi-file",
                "--assume-yes-for-downloads",
            ]
            if mingw64:
                cmd.append("--mingw64")
            cmd.append(str(src_item))
            print(f"[NUITKA] {src_item.relative_to(ROOT_DIR)} -> {dst_item.parent.relative_to(ROOT_DIR)}")
            subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)
            compiled_count += 1

        _sweep_build_junk(pkg_dst)

    return compiled_count


def _patch_embed_pth(dest_runtime: Path) -> None:
    """Mengaktifkan site-packages dan mendaftarkan root aplikasi ('..') di python*._pth."""
    for pth_file in dest_runtime.glob("python*._pth"):
        lines = [line.strip() for line in pth_file.read_text(encoding="utf-8").splitlines()]
        lines = ["import site" if line == "#import site" else line for line in lines]
        for entry in ("..", "Lib\\site-packages"):
            if entry not in lines:
                lines.append(entry)
        pth_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def bundle_python_runtime_windows(dest_runtime: Path, requirements_file: Path) -> None:
    """Membundel Python interpreter + seluruh library requirements.txt ke python_runtime/ (Windows)."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    machine = platform.machine().lower()
    embed_arch = "arm64" if machine in {"arm64", "aarch64"} else "amd64"
    embed_zip_name = f"python-{py_ver}-embed-{embed_arch}.zip"
    embed_url = f"https://www.python.org/ftp/python/{py_ver}/{embed_zip_name}"
    cache_dir = DIST_DIR / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    embed_zip = cache_dir / embed_zip_name

    if dest_runtime.exists():
        _rmtree_robust(dest_runtime)
    dest_runtime.mkdir(parents=True, exist_ok=True)

    print(f"[RUNTIME] Menyiapkan Python {py_ver} embeddable runtime ({embed_arch})...")
    try:
        if not embed_zip.is_file():
            print(f"[RUNTIME] Mengunduh {embed_url} ...")
            urllib.request.urlretrieve(embed_url, embed_zip)
        with zipfile.ZipFile(embed_zip, "r") as zf:
            zf.extractall(dest_runtime)
        _patch_embed_pth(dest_runtime)
    except Exception as exc:
        print(f"[WARN] Gagal mengunduh Python embeddable ({exc}). Menyalin base Python lokal sebagai fallback...")
        shutil.copytree(
            sys.base_prefix,
            dest_runtime,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                "*.pyc",
                "*.pyo",
                "test",
                "tests",
                "idlelib",
                "tkinter",
                "site-packages",
            ),
        )

    site_packages_dst = dest_runtime / "Lib" / "site-packages"
    site_packages_dst.mkdir(parents=True, exist_ok=True)

    if requirements_file.is_file():
        print(f"[RUNTIME] Menginstal dependensi dari {requirements_file.name} ke python_runtime/Lib/site-packages ...")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--target",
                str(site_packages_dst),
                "-r",
                str(requirements_file),
                "--upgrade",
            ],
            check=True,
        )


def bundle_python_runtime_posix(dest_runtime: Path, requirements_file: Path) -> None:
    """Membuat virtual environment mandiri di python_runtime/ untuk Linux/macOS."""
    if dest_runtime.exists():
        _rmtree_robust(dest_runtime)
    print("[RUNTIME] Membuat runtime Python (venv --copies) di python_runtime/ ...")
    subprocess.run([sys.executable, "-m", "venv", "--copies", str(dest_runtime)], check=True)
    pip_bin = dest_runtime / "bin" / "pip"
    if requirements_file.is_file():
        subprocess.run([str(pip_bin), "install", "-r", str(requirements_file)], check=True)


def stage_release_folder(
    stage_dir: Path,
    build_dir: Path,
    skip_runtime: bool,
    compiler_label: str,
) -> dict[str, object]:
    if stage_dir.exists():
        _rmtree_robust(stage_dir)

    stage_src = stage_dir / "src"
    stage_src.mkdir(parents=True, exist_ok=True)
    (stage_src / "__init__.py").write_text("", encoding="utf-8")

    # 1. Salin seluruh paket hasil kompilasi ke stage_dir/src/<pkg>/
    for pkg in TARGET_PACKAGES:
        src_pkg = build_dir / pkg
        dst_pkg = stage_src / pkg
        shutil.copytree(src_pkg, dst_pkg, ignore=_copytree_ignore_app)

    # 2. Tulis main.py terisolasi & launch.py
    src_main = ROOT_DIR / "main.py"
    if not src_main.is_file():
        raise FileNotFoundError(f"Entry-point main.py tidak ditemukan: {src_main}")
    raw_main = src_main.read_text(encoding="utf-8")
    if "from __future__ import annotations" in raw_main:
        raw_main = raw_main.replace(
            "from __future__ import annotations",
            f"from __future__ import annotations\n\n{ISOLATION_GUARD}",
            1,
        )
    else:
        raw_main = f"{ISOLATION_GUARD}\n{raw_main}"
    (stage_dir / "main.py").write_text(raw_main, encoding="utf-8")

    (stage_dir / "launch.py").write_text(LAUNCH_PY_CONTENT, encoding="utf-8")

    req_file = ROOT_DIR / "requirements.txt"
    if req_file.is_file():
        shutil.copy2(req_file, stage_dir / "requirements.txt")

    # 3. Tulis launcher start.bat (CRLF) & start.sh (LF)
    bat_bytes = START_BAT_CONTENT.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
    (stage_dir / "start.bat").write_bytes(bat_bytes)
    sh_path = stage_dir / "start.sh"
    sh_path.write_bytes(START_SH_CONTENT.replace("\r\n", "\n").encode("utf-8"))

    # 4. Bundel Python runtime + library pihak ketiga
    if not skip_runtime:
        rt_dir = stage_dir / "python_runtime"
        if os.name == "nt":
            bundle_python_runtime_windows(rt_dir, req_file)
        else:
            bundle_python_runtime_posix(rt_dir, req_file)

    # Pastikan folder temp/ tidak terbawa ke dalam staging ZIP
    staged_temp = stage_dir / "temp"
    if staged_temp.exists():
        _rmtree_robust(staged_temp)

    # 5. Hitung hash SHA-256 seluruh artefak terkemas untuk manifest.json
    files_meta: list[dict[str, object]] = []
    binary_count = 0
    for file_path in _iter_stage_files(stage_dir):
        rel = file_path.relative_to(stage_dir)
        if rel.parts[0] == "src" and _binary_module_stem(file_path) is not None:
            binary_count += 1
        files_meta.append(
            {
                "path": rel.as_posix(),
                "size": file_path.stat().st_size,
                "sha256": sha256_file(file_path),
            }
        )

    manifest: dict[str, object] = {
        "app": "PyMerge Studio",
        "mode": "standalone-pyd-with-runtime" if not skip_runtime else "pyd-modules-only",
        "package_layout": "src-namespaced",
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "abi_tag": f"cp{sys.version_info.major}{sys.version_info.minor}",
        "platform": f"{os.name}-{platform.system().lower()}-{platform.machine().lower()}",
        "compiler": compiler_label,
        "temp_dir_policy": "app-root/temp (excluded from archive, created at runtime)",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "runtime_bundled": not skip_runtime,
        "binary_module_count": binary_count,
        "file_count": len(files_meta),
        "files": files_meta,
    }
    (stage_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _make_zip_info(file_path: Path, rel: Path, arcname: str) -> zipfile.ZipInfo:
    try:
        info = zipfile.ZipInfo.from_file(file_path, arcname)
    except ValueError:
        # Fallback jika ada file dengan timestamp sebelum 1980-01-01
        info = zipfile.ZipInfo(arcname)

    info.compress_type = zipfile.ZIP_DEFLATED
    is_posix_runtime_bin = (
        os.name != "nt"
        and len(rel.parts) >= 3
        and rel.parts[0] == "python_runtime"
        and rel.parts[1] == "bin"
        and os.access(file_path, os.X_OK)
    )
    info.external_attr = (0o100755 << 16) if (file_path.name == "start.sh" or is_posix_runtime_bin) else (0o100644 << 16)
    return info


def create_zip(stage_dir: Path, zip_path: Path, root_folder_name: str) -> int:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in _iter_stage_files(stage_dir):
            rel = file_path.relative_to(stage_dir)
            arcname = (Path(root_folder_name) / rel).as_posix()
            info = _make_zip_info(file_path, rel, arcname)
            with file_path.open("rb") as f:
                zf.writestr(info, f.read())
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    abi_tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    os_tag = "win" if os.name == "nt" else platform.system().lower()
    default_zip = f"PyMergeStudio-standalone-{abi_tag}-{os_tag}.zip"

    parser = argparse.ArgumentParser(
        description="Build standalone ZIP PyMerge Studio (Nuitka .pyd/.so + Python Runtime + start.bat/sh)."
    )
    parser.add_argument("--mingw64", action="store_true", help="Gunakan compiler MinGW64 saat kompilasi Nuitka.")
    parser.add_argument("--skip-compile", action="store_true", help="Lewati kompilasi Nuitka jika build/ sudah berisi .pyd/.so.")
    parser.add_argument("--skip-runtime", action="store_true", help="Jangan sertakan folder python_runtime/.")
    parser.add_argument(
        "--clean-temp",
        action="store_true",
        help="Hapus sisa subfolder clone Git (g_* / pymerge_git_*) di folder temp/ root proyek sebelum build.",
    )
    parser.add_argument("--zip-name", default=default_zip, help=f"Nama file ZIP hasil build (default: {default_zip}).")
    args = parser.parse_args(argv)

    if args.clean_temp:
        removed_temp = cleanup_app_temp_dir(APP_TEMP_DIR)
        print(f"[TEMP] Membersihkan {removed_temp} subfolder clone Git di {APP_TEMP_DIR}")

    if args.skip_compile:
        compiler_label = "skipped (reused build/)"
    elif args.mingw64:
        compiler_label = "mingw64"
    elif os.name == "nt":
        compiler_label = "msvc/auto"
    else:
        compiler_label = "gcc/clang/auto"

    if not args.skip_compile:
        ensure_nuitka()
        compiled = compile_packages_with_nuitka(SRC_DIR, BUILD_DIR, mingw64=args.mingw64)
        print(f"[OK] Kompilasi selesai: {compiled} modul dikompilasi ke .pyd/.so")

    valid_bins = validate_build_matches_src(SRC_DIR, BUILD_DIR)
    print(f"[OK] Validasi sinkronisasi src/ <-> build/ lulus ({len(valid_bins)} modul biner valid).")

    stage_dir = DIST_DIR / "_stage_standalone"
    zip_path = DIST_DIR / args.zip_name
    try:
        manifest = stage_release_folder(
            stage_dir=stage_dir,
            build_dir=BUILD_DIR,
            skip_runtime=args.skip_runtime,
            compiler_label=compiler_label,
        )
        print(f"[ZIP] Mengemas ke {zip_path} ...")
        total_zipped = create_zip(stage_dir, zip_path, root_folder_name="PyMergeStudio")
    finally:
        if stage_dir.exists():
            _rmtree_robust(stage_dir)

    print("=" * 64)
    print(f"[SUCCESS] Standalone ZIP siap pakai: {zip_path}")
    print(f"          File terkemas : {total_zipped} (biner: {manifest['binary_module_count']})")
    print(f"          Ukuran        : {zip_path.stat().st_size / (1024 * 1024):.2f} MB")
    print(f"          SHA256        : {sha256_file(zip_path)}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())