"""Skrip pengemasan ZIP lengkap untuk PyMerge Studio (tanpa .exe aplikasi, berbasis .pyd + runtime opsional)."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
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
EXCLUDED_NAMES: set[str] = {"__pycache__", ".venv", "venv", ".git", ".pytest_cache", ".mypy_cache"}
EXCLUDED_SUFFIXES: set[str] = {".pyc", ".pyo", ".log", ".tmp", ".obj", ".ilk", ".exp", ".pdb"}

START_BAT_CONTENT = """@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PY_CMD="
if exist "%~dp0python_runtime\\python.exe" (
    set "PY_CMD=%~dp0python_runtime\\python.exe"
) else if exist "%~dp0.venv\\Scripts\\python.exe" (
    set "PY_CMD=%~dp0.venv\\Scripts\\python.exe"
) else (
    where python >nul 2>&1 && set "PY_CMD=python"
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python runtime tidak ditemukan. Sertakan folder python_runtime\\ atau install Python yang cocok dengan ABI .pyd.
    pause
    exit /b 1
)

set "PYTHONNOUSERSITE=1"
set "PYTHONPATH=%~dp0"

if exist "%~dp0launch.py" (
    "%PY_CMD%" "%~dp0launch.py" %*
) else (
    "%PY_CMD%" "%~dp0main.py" %*
)

set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo [ERROR] Aplikasi keluar dengan kode %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
"""

START_SH_CONTENT = """#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY_CMD=""
if [[ -x "$SCRIPT_DIR/python_runtime/bin/python3" ]]; then
  PY_CMD="$SCRIPT_DIR/python_runtime/bin/python3"
elif [[ -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
  PY_CMD="$SCRIPT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY_CMD="$(command -v python3)"
else
  echo "[ERROR] python3 tidak ditemukan." >&2
  exit 1
fi

export PYTHONNOUSERSITE=1
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"

if [[ -f "$SCRIPT_DIR/launch.py" ]]; then
  exec "$PY_CMD" "$SCRIPT_DIR/launch.py" "$@"
else
  exec "$PY_CMD" "$SCRIPT_DIR/main.py" "$@"
fi
"""

ISOLATION_GUARD = """# --- AUTO-GENERATED RUNTIME ISOLATION GUARD (PYMERGE STUDIO BUILD) ---
import sys as _sys
from pathlib import Path as _Path

_BUILD_ROOT = _Path(__file__).resolve().parent
_DEV_SRC_ROOT = _BUILD_ROOT.parent / "src"
_sys.path = [p for p in _sys.path if _Path(p).resolve() != _DEV_SRC_ROOT.resolve()]
if str(_BUILD_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_BUILD_ROOT))
# -----------------------------------------------------------------------
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def should_exclude(path: Path) -> bool:
    if any(part in EXCLUDED_NAMES for part in path.parts):
        return True
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    if path.suffix.lower() == ".exe" and "python_runtime" not in path.parts:
        return True
    return False


def stage_main_entrypoint(dest_dir: Path) -> None:
    src_main = ROOT_DIR / "main.py"
    if not src_main.is_file():
        return
    raw_code = src_main.read_text(encoding="utf-8")
    future_line = "from __future__ import annotations"
    if future_line in raw_code:
        staged_code = raw_code.replace(future_line, f"{future_line}\n\n{ISOLATION_GUARD}", 1)
    else:
        staged_code = f"{ISOLATION_GUARD}\n{raw_code}"
    (dest_dir / "main.py").write_text(staged_code, encoding="utf-8")


def compile_with_nuitka(src_dir: Path, build_dir: Path, mingw64: bool) -> None:
    build_script = ROOT_DIR / "scripts" / "build_pyd.py"
    if build_script.is_file():
        cmd = [sys.executable, str(build_script)]
        if mingw64:
            cmd.append("--mingw64")
        subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)
        return

    if not src_dir.is_dir():
        raise FileNotFoundError(f"Direktori src/ tidak ditemukan: {src_dir}")

    build_dir.mkdir(parents=True, exist_ok=True)
    stage_main_entrypoint(build_dir)

    req_file = ROOT_DIR / "requirements.txt"
    if req_file.is_file():
        shutil.copy2(req_file, build_dir / "requirements.txt")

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
            subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)


def validate_build_artifacts(build_dir: Path, require_binary: bool) -> list[Path]:
    if not build_dir.is_dir():
        raise FileNotFoundError(f"Folder build tidak ditemukan: {build_dir}")

    binaries: list[Path] = []
    for pkg in TARGET_PACKAGES:
        pkg_dir = build_dir / pkg
        if not pkg_dir.is_dir():
            raise FileNotFoundError(f"Paket build hilang: {pkg_dir}")
        binaries.extend(pkg_dir.rglob("*.pyd"))
        binaries.extend(pkg_dir.rglob("*.so"))

    if require_binary and not binaries:
        raise RuntimeError(
            "Tidak ditemukan file .pyd/.so di folder build/. Gunakan --compile untuk kompilasi Nuitka "
            "atau --allow-missing-pyd untuk uji struktur ZIP."
        )
    return binaries


def stage_bundle(
    build_dir: Path,
    stage_dir: Path,
    runtime_dir: Path | None,
    include_bat: bool,
    include_sh: bool,
) -> dict[str, object]:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    copied_files: list[dict[str, object]] = []

    def copy_into_stage(src: Path, rel_dest: Path) -> None:
        dst = stage_dir / rel_dest
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied_files.append(
            {
                "path": rel_dest.as_posix(),
                "size": dst.stat().st_size,
                "sha256": sha256_file(dst),
            }
        )

    for pkg in TARGET_PACKAGES:
        src_pkg = build_dir / pkg
        for item in sorted(src_pkg.rglob("*")):
            if item.is_dir() or should_exclude(item.relative_to(build_dir)):
                continue
            rel = item.relative_to(build_dir)
            copy_into_stage(item, rel)

    for fname in ("launch.py", "main.py", "requirements.txt"):
        candidate = build_dir / fname
        if candidate.is_file():
            copy_into_stage(candidate, Path(fname))
        elif fname != "launch.py" and (ROOT_DIR / fname).is_file():
            copy_into_stage(ROOT_DIR / fname, Path(fname))

    if runtime_dir is not None:
        resolved_rt = runtime_dir.resolve()
        if not resolved_rt.is_dir():
            raise FileNotFoundError(f"Folder python_runtime tidak ditemukan: {resolved_rt}")
        for item in sorted(resolved_rt.rglob("*")):
            if item.is_dir():
                continue
            rel = Path("python_runtime") / item.relative_to(resolved_rt)
            if any(part in EXCLUDED_NAMES for part in rel.parts) or item.suffix.lower() in {".pyc", ".pyo"}:
                continue
            copy_into_stage(item, rel)

    if include_bat:
        bat_path = stage_dir / "start.bat"
        bat_path.write_text(START_BAT_CONTENT, encoding="utf-8")
        copied_files.append({"path": "start.bat", "size": bat_path.stat().st_size, "sha256": sha256_file(bat_path)})

    if include_sh:
        sh_path = stage_dir / "start.sh"
        sh_path.write_bytes(START_SH_CONTENT.replace("\r\n", "\n").encode("utf-8"))
        copied_files.append({"path": "start.sh", "size": sh_path.stat().st_size, "sha256": sha256_file(sh_path)})

    manifest = {
        "app": "PyMerge Studio",
        "distribution_mode": "compiled-modules-no-exe",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "packages": list(TARGET_PACKAGES),
        "runtime_bundled": runtime_dir is not None,
        "file_count": len(copied_files),
        "files": copied_files,
    }
    (stage_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def create_zip_archive(stage_dir: Path, zip_path: Path, root_folder_name: str) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_dir():
                continue
            rel = file_path.relative_to(stage_dir)
            arcname = (Path(root_folder_name) / rel).as_posix()
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 << 16) if file_path.name == "start.sh" else (0o100644 << 16)
            with file_path.open("rb") as src_f:
                zf.writestr(info, src_f.read())

    return zip_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Kompilasi opsional Nuitka (.pyd/.so) + kemasan ZIP lengkap PyMerge Studio tanpa .exe."
    )
    parser.add_argument("--src-dir", type=Path, default=SRC_DIR, help="Direktori sumber src/.")
    parser.add_argument("--build-dir", type=Path, default=BUILD_DIR, help="Direktori hasil build/.")
    parser.add_argument("--dist-dir", type=Path, default=DIST_DIR, help="Direktori keluaran ZIP.")
    parser.add_argument("--runtime-dir", type=Path, default=None, help="Folder runtime Python portabel opsional.")
    parser.add_argument("--zip-name", default="PyMergeStudio-portable.zip", help="Nama file ZIP keluaran.")
    parser.add_argument("--folder-name", default="PyMergeStudio", help="Nama folder akar di dalam ZIP.")
    parser.add_argument("--compile", action="store_true", help="Jalankan kompilasi Nuitka sebelum mengemas ZIP.")
    parser.add_argument("--mingw64", action="store_true", help="Gunakan MinGW64 saat kompilasi Nuitka.")
    parser.add_argument("--no-bat", action="store_true", help="Jangan sertakan start.bat.")
    parser.add_argument("--no-sh", action="store_true", help="Jangan sertakan start.sh.")
    parser.add_argument(
        "--allow-missing-pyd",
        action="store_true",
        help="Izinkan pengemasan tanpa .pyd/.so (hanya untuk uji struktur).",
    )
    args = parser.parse_args(argv)

    if args.compile:
        compile_with_nuitka(src_dir=args.src_dir, build_dir=args.build_dir, mingw64=args.mingw64)

    binaries = validate_build_artifacts(args.build_dir, require_binary=not args.allow_missing_pyd)
    stage_dir = args.dist_dir / "_stage_pymerge"

    try:
        manifest = stage_bundle(
            build_dir=args.build_dir,
            stage_dir=stage_dir,
            runtime_dir=args.runtime_dir,
            include_bat=not args.no_bat,
            include_sh=not args.no_sh,
        )
        zip_path = args.dist_dir / args.zip_name
        create_zip_archive(stage_dir=stage_dir, zip_path=zip_path, root_folder_name=args.folder_name)
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir)

    print(f"[OK] ZIP dibuat: {zip_path} ({zip_path.stat().st_size:,} byte)")
    print(f"[OK] Total file terkemas: {manifest['file_count']} | Modul biner terdeteksi: {len(binaries)}")
    print(f"[OK] SHA-256 ZIP: {sha256_file(zip_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())