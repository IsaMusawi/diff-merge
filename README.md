# PyMerge Studio

**PyMerge Studio** adalah aplikasi desktop perbandingan dan penggabungan (*file/folder comparison & merging*) lintas-format berbasis **Python 3.11+** dan **PyQt6**, terinspirasi dari *Araxis Merge*.

## Fitur Utama
- **Two-Way & Three-Way Text Diff/Merge:** Perbandingan baris dan karakter (*in-line*) secara *real-time* dengan panel *common ancestor* di tengah, deteksi konflik otomatis, dan tombol **Automatic merge to common ancestor**.
- **Synchronization Links:** Penempatan titik jangkar manual untuk memaksa penyelarasan blok kode tertentu sebelum algoritma diff dijalankan.
- **Visual Linking Canvas & Overview Strip:** Kurva Bezier halus dengan tombol aksi cepat saat *hover* serta peta ikhtisar interaktif di samping *scrollbar*.
- **Collapse / Expand Granular:** Melipat atau membentangkan blok kode yang tidak berubah maupun blok perubahan secara individual maupun massal (*Collapse All / Expand All*).
- **Folder Comparison & Strict One-Way Sync:** Pemindaian direktori rekursif termasuk inspeksi arsip `.zip` dan `.tar` sebagai folder virtual, mode *split-view* (**Two-way with file comparison**), serta sinkronisasi satu arah ketat (**hanya panel Source yang dimodifikasi; panel Target bersifat read-only**).
- **Multi-Format Parsers:** Mendukung dokumen kantor (`.docx`, `.xlsx`, `.pdf`, `.odt`, `.rtf`, `.doc`, `.xls`), perbandingan gambar piksel-demi-piksel, dan inspeksi *hex dump* biner.
- **Laporan & Integrasi Sistem:** Ekspor laporan HTML, HTML Slideshow interaktif, XML, dan UNIX `diff`; integrasi SCM (Git, SVN, Perforce, Mercurial, TFS); serta integrasi menu konteks klik kanan Windows 11 tanpa hak Administrator.

## Instalasi

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

## Pymerge configuration as default for git diff    
git config --global diff.tool pymerge
git config --global difftool.pymerge.cmd "python \"C:/Path/Ke/pymerge_studio/main.py\" --diff \"$LOCAL\" \"$REMOTE\""
git config --global difftool.prompt false

git config --global merge.tool pymerge
git config --global mergetool.pymerge.cmd "python \"C:/Path/Ke/pymerge_studio/main.py\" --merge \"$LOCAL\" \"$BASE\" \"$REMOTE\" -o \"$MERGED\""
git config --global mergetool.trustExitCode true

:: Build penuh + bundel runtime (MinGW64)
python scripts\build_standalone_zip.py --mingw64

:: Build penuh sambil membersihkan sisa clone Git di temp\ root proyek
python scripts\build_standalone_zip.py --mingw64 --clean-temp

:: Kemas ulang ZIP tanpa kompilasi ulang (tetap tervalidasi terhadap src\)
python scripts\build_standalone_zip.py --skip-compile


start.bat --folder https://github.com/org/repo/tree/develop C:\Project\Lokal
