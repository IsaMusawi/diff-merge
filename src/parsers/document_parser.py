"""Ekstraksi lapisan teks dari .docx, .xlsx, .pdf, .odt, .rtf, teks biasa, serta fallback .doc/.xls."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from src.core.folder_sync import FolderScanner


class DocumentKind(str, Enum):
    """Klasifikasi format berkas untuk menentukan pipeline perbandingan yang sesuai."""

    TEXT = "text"
    DOCX = "docx"
    XLSX = "xlsx"
    PDF = "pdf"
    ODT = "odt"
    RTF = "rtf"
    LEGACY_DOC = "legacy_doc"
    LEGACY_XLS = "legacy_xls"
    IMAGE = "image"
    BINARY = "binary"


@dataclass(slots=True)
class ParsedDocument:
    """Hasil deteksi dan ekstraksi teks dari suatu berkas."""

    source_ref: str
    kind: DocumentKind
    text: str
    encoding: str = "utf-8"
    metadata_note: str = ""


class DocumentParser:
    """Ekstraktor teks lintas-dokumen dengan dukungan file disk maupun arsip virtual .zip/.tar."""

    IMAGE_EXTENSIONS: frozenset[str] = frozenset(
        {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tiff", ".tif", ".webp", ".ico"}
    )

    BINARY_EXTENSIONS: frozenset[str] = frozenset(
        {
            ".exe",
            ".dll",
            ".so",
            ".dylib",
            ".bin",
            ".dat",
            ".obj",
            ".o",
            ".a",
            ".lib",
            ".class",
            ".pyc",
            ".pyo",
            ".wasm",
            ".db",
            ".sqlite",
            ".sqlite3",
            ".iso",
            ".img",
            ".msi",
            ".cab",
            ".7z",
            ".rar",
        }
    )

    @classmethod
    def detect_kind(cls, path_ref: str) -> DocumentKind:
        """Menentukan jenis berkas berdasarkan ekstensi dan heuristik konten."""
        clean_name = path_ref.split("::", 1)[-1] if "::" in path_ref else path_ref
        ext = Path(clean_name).suffix.lower()

        if ext in cls.IMAGE_EXTENSIONS:
            return DocumentKind.IMAGE
        if ext == ".docx":
            return DocumentKind.DOCX
        if ext == ".xlsx":
            return DocumentKind.XLSX
        if ext == ".pdf":
            return DocumentKind.PDF
        if ext == ".odt":
            return DocumentKind.ODT
        if ext == ".rtf":
            return DocumentKind.RTF
        if ext == ".doc":
            return DocumentKind.LEGACY_DOC
        if ext == ".xls":
            return DocumentKind.LEGACY_XLS
        if ext in cls.BINARY_EXTENSIONS:
            return DocumentKind.BINARY

        # Heuristik byte awal untuk membedakan teks vs biner tanpa ekstensi baku
        try:
            raw = FolderScanner.read_virtual_bytes(path_ref)[:8192]
            if not raw:
                return DocumentKind.TEXT
            if raw.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")):
                return DocumentKind.TEXT
            if b"\x00" in raw:
                return DocumentKind.BINARY
        except OSError:
            return DocumentKind.TEXT

        return DocumentKind.TEXT

    def parse(self, path_ref: str) -> ParsedDocument:
        """Membaca dan mengekstrak teks terstruktur dari dokumen atau berkas teks."""
        kind = self.detect_kind(path_ref)
        raw_bytes = FolderScanner.read_virtual_bytes(path_ref)

        if kind == DocumentKind.DOCX:
            return self._parse_docx(path_ref, raw_bytes)
        if kind == DocumentKind.XLSX:
            return self._parse_xlsx(path_ref, raw_bytes)
        if kind == DocumentKind.PDF:
            return self._parse_pdf(path_ref, raw_bytes)
        if kind == DocumentKind.ODT:
            return self._parse_odt(path_ref, raw_bytes)
        if kind == DocumentKind.RTF:
            return self._parse_rtf(path_ref, raw_bytes)
        if kind == DocumentKind.LEGACY_DOC:
            return self._parse_legacy_doc(path_ref, raw_bytes)
        if kind == DocumentKind.LEGACY_XLS:
            return self._parse_legacy_xls(path_ref, raw_bytes)
        if kind in (DocumentKind.IMAGE, DocumentKind.BINARY):
            return ParsedDocument(
                source_ref=path_ref,
                kind=kind,
                text="",
                encoding="binary",
                metadata_note=f"Berkas {kind.value.upper()} ({len(raw_bytes):,} byte)",
            )

        text, encoding = self._decode_text_bytes(raw_bytes)
        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.TEXT,
            text=text,
            encoding=encoding,
        )

    @staticmethod
    def _decode_text_bytes(raw_bytes: bytes) -> tuple[str, str]:
        """Mendekode byte teks dengan deteksi BOM dan fallback encoding yang aman."""
        if not raw_bytes:
            return "", "utf-8"

        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            return raw_bytes.decode("utf-8-sig", errors="replace"), "utf-8-sig"
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw_bytes.decode("utf-16", errors="replace"), "utf-16"

        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                return raw_bytes.decode(enc), enc
            except UnicodeDecodeError:
                continue

        return raw_bytes.decode("utf-8", errors="replace"), "utf-8"

    @staticmethod
    def _parse_docx(path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Ekstraksi paragraf dan tabel dari Microsoft Word (.docx)."""
        import docx

        document = docx.Document(io.BytesIO(raw_bytes))
        output_lines: list[str] = []

        for para in document.paragraphs:
            style_name = para.style.name if para.style is not None else ""
            text = para.text
            if style_name.startswith("Heading") and text.strip():
                output_lines.append(f"# {text}")
            else:
                output_lines.append(text)

        for idx, table in enumerate(document.tables, start=1):
            output_lines.append("")
            output_lines.append(f"[Table {idx}]")
            for row in table.rows:
                cells = [cell.text.replace("\n", " ").strip() for cell in row.cells]
                output_lines.append(" | ".join(cells))

        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.DOCX,
            text="\n".join(output_lines),
            metadata_note=f"DOCX ({len(document.paragraphs)} paragraf, {len(document.tables)} tabel)",
        )

    @staticmethod
    def _parse_xlsx(path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Ekstraksi seluruh lembar kerja dan sel dari Microsoft Excel (.xlsx)."""
        import openpyxl

        workbook = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
        output_lines: list[str] = []

        try:
            for sheet_name in workbook.sheetnames:
                sheet = workbook[sheet_name]
                output_lines.append(f"=== [Sheet: {sheet_name}] ===")
                for row_idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                    formatted_cells = ["" if val is None else str(val) for val in row]
                    # Pangkas sel kosong di ujung kanan agar baris ringkas
                    while formatted_cells and formatted_cells[-1] == "":
                        formatted_cells.pop()
                    if formatted_cells:
                        output_lines.append(f"R{row_idx:04d}: " + "\t".join(formatted_cells))
                output_lines.append("")
        finally:
            workbook.close()

        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.XLSX,
            text="\n".join(output_lines),
            metadata_note=f"XLSX ({len(workbook.sheetnames)} sheet)",
        )

    @staticmethod
    def _parse_pdf(path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Ekstraksi lapisan teks per halaman dari dokumen PDF (.pdf)."""
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        output_lines: list[str] = []

        for page_num, page in enumerate(reader.pages, start=1):
            output_lines.append(f"--- [Page {page_num} / {len(reader.pages)}] ---")
            extracted = page.extract_text() or ""
            output_lines.extend(extracted.splitlines())
            output_lines.append("")

        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.PDF,
            text="\n".join(output_lines),
            metadata_note=f"PDF ({len(reader.pages)} halaman)",
        )

    @staticmethod
    def _parse_odt(path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Ekstraksi paragraf, heading, dan tabel dari OpenDocument Text (.odt)."""
        from odf import table, text
        from odf.opendocument import load
        from odf.teletype import extractText

        doc = load(io.BytesIO(raw_bytes))
        output_lines: list[str] = []

        for element in doc.text.childNodes:
            tag_name = getattr(element, "qname", ("", ""))[1]
            if tag_name in ("h", "p"):
                line_text = extractText(element)
                if tag_name == "h" and line_text.strip():
                    output_lines.append(f"# {line_text}")
                else:
                    output_lines.append(line_text)
            elif tag_name == "table":
                output_lines.append("")
                output_lines.append("[ODT Table]")
                for row in element.getElementsByType(table.TableRow):
                    row_cells: list[str] = []
                    for cell in row.getElementsByType(table.TableCell):
                        cell_paras = [extractText(p) for p in cell.getElementsByType(text.P)]
                        row_cells.append(" ".join(cell_paras).strip())
                    output_lines.append(" | ".join(row_cells))

        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.ODT,
            text="\n".join(output_lines),
            metadata_note="OpenDocument Text (.odt)",
        )

    @staticmethod
    def _parse_rtf(path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Ekstraksi teks polos dari Rich Text Format (.rtf)."""
        from striprtf.striprtf import rtf_to_text

        decoded = raw_bytes.decode("cp1252", errors="replace")
        plain = rtf_to_text(decoded)
        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.RTF,
            text=plain,
            metadata_note="Rich Text Format (.rtf)",
        )

    @classmethod
    def _extract_ole_strings_fallback(cls, raw_bytes: bytes) -> str:
        """Ekstraktor fallback murni Python untuk aliran teks UTF-16LE dan ASCII pada berkas OLE2 (.doc/.xls)."""
        chunks: list[str] = []

        # 1. Ekstrak blok teks UTF-16LE (umum pada struktur Word/Excel BIFF8)
        utf16_matches = re.findall(b"(?:[\x20-\x7e\r\n\t]\x00){5,}", raw_bytes)
        for match in utf16_matches:
            try:
                decoded = match.decode("utf-16le", errors="ignore").strip()
                if decoded and not decoded.startswith(("Root Entry", "WordDocument", "SummaryInformation")):
                    chunks.append(decoded)
            except UnicodeDecodeError:
                continue

        # 2. Ekstrak blok teks ASCII/CP1252 yang terbaca jika UTF-16LE minim
        if len(chunks) < 3:
            ascii_matches = re.findall(b"[\x20-\x7e\r\n\t]{8,}", raw_bytes)
            for match in ascii_matches:
                decoded = match.decode("cp1252", errors="ignore").strip()
                if decoded:
                    chunks.append(decoded)

        deduped: list[str] = []
        seen: set[str] = set()
        for item in chunks:
            for line in item.splitlines():
                clean = line.strip()
                if clean and clean not in seen:
                    seen.add(clean)
                    deduped.append(clean)

        return "\n".join(deduped)

    def _parse_legacy_doc(self, path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Fallback ekstraksi teks untuk Microsoft Word 97-2003 (.doc)."""
        if "::" not in path_ref and Path(path_ref).exists():
            for tool in ("antiword", "catdoc"):
                if shutil.which(tool) is not None:
                    res = subprocess.run(
                        [tool, str(Path(path_ref).resolve())],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        shell=False,
                        check=False,
                        timeout=15,
                    )
                    if res.returncode == 0 and res.stdout.strip():
                        return ParsedDocument(
                            source_ref=path_ref,
                            kind=DocumentKind.LEGACY_DOC,
                            text=res.stdout,
                            metadata_note=f"Legacy .doc (via {tool})",
                        )

        extracted = self._extract_ole_strings_fallback(raw_bytes)
        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.LEGACY_DOC,
            text=extracted,
            metadata_note="Legacy .doc (OLE2 stream fallback)",
        )

    def _parse_legacy_xls(self, path_ref: str, raw_bytes: bytes) -> ParsedDocument:
        """Fallback ekstraksi teks untuk Microsoft Excel 97-2003 (.xls)."""
        if "::" not in path_ref and Path(path_ref).exists() and shutil.which("xls2csv") is not None:
            res = subprocess.run(
                ["xls2csv", str(Path(path_ref).resolve())],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
                timeout=15,
            )
            if res.returncode == 0 and res.stdout.strip():
                return ParsedDocument(
                    source_ref=path_ref,
                    kind=DocumentKind.LEGACY_XLS,
                    text=res.stdout,
                    metadata_note="Legacy .xls (via xls2csv)",
                )

        extracted = self._extract_ole_strings_fallback(raw_bytes)
        return ParsedDocument(
            source_ref=path_ref,
            kind=DocumentKind.LEGACY_XLS,
            text=extracted,
            metadata_note="Legacy .xls (BIFF/OLE2 stream fallback)",
        )