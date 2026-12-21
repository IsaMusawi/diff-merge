"""All-in-one Builder: Kompilasi Nuitka (.pyd/.so) + Bundel Python Runtime & Library + Launcher (.bat/.sh) -> ZIP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
BUILD_DIR = ROOT_DIR / "build"
DIST_DIR = ROOT_DIR / "dist"

TARGET_PACKAGES: tuple[str, ...] = (
    "core",
    "integrations",
    "parsers",
    "reports",
    "ui",
)

KEEP_AS_PY: set[str] = {"__init__.py", "__main__.py"}
EXCLUDED_NAMES: set[str] = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache"}
EXCLUDED_SUFFIXES: set[str] = {".pyc", ".pyo", ".log", ".tmp", ".obj", ".ilk", ".exp", ".pdb"}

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

    build_dir.mkdir(parents=True, exist_ok=True)
    compiled_count = 0

    for pkg in TARGET_PACKAGES:
        pkg_src = src_dir / pkg
        pkg_dst = build_dir / pkg
        if not pkg_src.is_dir():
            raise FileNotFoundError(f"Paket '{pkg}' tidak ditemukan di {pkg_src}")
        if pkg_dst.exists():
            shutil.rmtree(pkg_dst)
        pkg_dst.mkdir(parents=True, exist_ok=True)

        for src_item in sorted(pkg_src.rglob("*")):
            if src_item.is_dir() or "__pycache__" in src_item.parts:
                continue
            rel = src_item.relative_to(pkg_src)
            dst_item = pkg_dst / rel
            dst_item.parent.mkdir(parents=True, exist_ok=True)

            if src_item.name in KEEP_AS_PY or src_item.suffix != ".py":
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

    return compiled_count


def bundle_python_runtime_windows(dest_runtime: Path, requirements_file: Path) -> None:
    """Membundel Python interpreter + seluruh library requirements.txt ke python_runtime/ (Windows)."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    embed_zip_name = f"python-{py_ver}-embed-amd64.zip"
    embed_url = f"https://www.python.org/ftp/python/{py_ver}/{embed_zip_name}"
    cache_dir = DIST_DIR / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    embed_zip = cache_dir / embed_zip_name

    if dest_runtime.exists():
        shutil.rmtree(dest_runtime)
    dest_runtime.mkdir(parents=True, exist_ok=True)

    print(f"[RUNTIME] Menyiapkan Python {py_ver} embeddable runtime...")
    try:
        if not embed_zip.is_file():
            print(f"[RUNTIME] Mengunduh {embed_url} ...")
            urllib.request.urlretrieve(embed_url, embed_zip)
        with zipfile.ZipFile(embed_zip, "r") as zf:
            zf.extractall(dest_runtime)

        # Aktifkan site-packages di file python3XX._pth
        for pth_file in dest_runtime.glob("python*._pth"):
            content = pth_file.read_text(encoding="utf-8")
            content = content.replace("#import site", "import site")
            if "Lib\\site-packages" not in content:
                content += "\nLib\\site-packages\n"
            pth_file.write_text(content, encoding="utf-8")
    except Exception as exc:
        print(f"[WARN] Gagal mengunduh Python embeddable ({exc}). Menyalin base Python lokal sebagai fallback...")
        shutil.copytree(
            sys.base_prefix,
            dest_runtime,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test", "tests", "idlelib", "tkinter"),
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
        shutil.rmtree(dest_runtime)
    print("[RUNTIME] Membuat runtime Python (venv --copies) di python_runtime/ ...")
    subprocess.run([sys.executable, "-m", "venv", "--copies", str(dest_runtime)], check=True)
    pip_bin = dest_runtime / "bin" / "pip"
    if requirements_file.is_file():
        subprocess.run([str(pip_bin), "install", "-r", str(requirements_file)], check=True)


def stage_release_folder(stage_dir: Path, build_dir: Path, skip_runtime: bool) -> dict[str, object]:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_src = stage_dir / "src"
    stage_src.mkdir(parents=True, exist_ok=True)
    (stage_src / "__init__.py").write_text("", encoding="utf-8")

    for pkg in TARGET_PACKAGES:
        src_pkg = build_dir / pkg
        dst_pkg = stage_src / pkg
        shutil.copytree(
            src_pkg,
            dst_pkg,
            ignore=shutil.ignore_patterns(*EXCLUDED_NAMES, "*.pyc", "*.pyo", "*.obj", "*.pdb"),
        )

    # 2. Tulis main.py terisolasi & launch.py
    src_main = ROOT_DIR / "main.py"
    if src_main.is_file():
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

    # 3. Tulis launcher start.bat & start.sh
    (stage_dir / "start.bat").write_text(START_BAT_CONTENT, encoding="utf-8")
    sh_path = stage_dir / "start.sh"
    sh_path.write_bytes(START_SH_CONTENT.replace("\r\n", "\n").encode("utf-8"))

    # 4. Bundel Python runtime + library pihak ketiga
    if not skip_runtime:
        rt_dir = stage_dir / "python_runtime"
        if os.name == "nt":
            bundle_python_runtime_windows(rt_dir, req_file)
        else:
            bundle_python_runtime_posix(rt_dir, req_file)

    manifest = {
        "app": "PyMerge Studio",
        "mode": "standalone-pyd-with-runtime",
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "runtime_bundled": not skip_runtime,
    }
    (stage_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def create_zip(stage_dir: Path, zip_path: Path, root_folder_name: str) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_dir():
                continue
            rel = file_path.relative_to(stage_dir)
            if any(part in EXCLUDED_NAMES for part in rel.parts) or file_path.suffix.lower() in EXCLUDED_SUFFIXES:
                continue
            arcname = (Path(root_folder_name) / rel).as_posix()
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 << 16) if file_path.name == "start.sh" else (0o100644 << 16)
            with file_path.open("rb") as f:
                zf.writestr(info, f.read())


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone ZIP PyMerge Studio (Nuitka .pyd + Python Runtime + start.bat/sh).")
    parser.add_argument("--mingw64", action="store_true", help="Gunakan compiler MinGW64 saat kompilasi Nuitka.")
    parser.add_argument("--skip-compile", action="store_true", help="Lewati kompilasi Nuitka jika build/ sudah berisi .pyd.")
    parser.add_argument("--skip-runtime", action="store_true", help="Jangan sertakan folder python_runtime/.")
    parser.add_argument("--zip-name", default="PyMergeStudio-standalone-cp312.zip", help="Nama file ZIP hasil build.")
    args = parser.parse_args()

    if not args.skip_compile:
        ensure_nuitka()
        compiled = compile_packages_with_nuitka(SRC_DIR, BUILD_DIR, mingw64=args.mingw64)
        print(f"[OK] Kompilasi selesai: {compiled} modul dikompilasi ke .pyd/.so")

    stage_dir = DIST_DIR / "_stage_standalone"
    zip_path = DIST_DIR / args.zip_name
    try:
        stage_release_folder(stage_dir, BUILD_DIR, skip_runtime=args.skip_runtime)
        print(f"[ZIP] Mengemas ke {zip_path} ...")
        create_zip(stage_dir, zip_path, root_folder_name="PyMergeStudio")
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir)

    print("=" * 64)
    print(f"[SUCCESS] Standalone ZIP siap pakai: {zip_path}")
    print(f"          Ukuran : {zip_path.stat().st_size / (1024 * 1024):.2f} MB")
    print(f"          SHA256 : {sha256_file(zip_path)}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())