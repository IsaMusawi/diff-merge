@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if exist "build\.venv\Scripts\activate.bat" (
    call "build\.venv\Scripts\activate.bat"
) else if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)

python -c "import nuitka" >nul 2>&1
if errorlevel 1 (
    pip install nuitka ordered-set zstandard
    if errorlevel 1 exit /b 1
)

if exist "scripts\build_pyd.py" (
    python scripts\build_pyd.py %*
    exit /b %ERRORLEVEL%
)

echo [ERROR] scripts\build_pyd.py tidak ditemukan.
exit /b 1