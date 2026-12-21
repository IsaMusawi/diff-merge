"""Pre-processor untuk normalisasi whitespace, line endings (CRLF/LF), dan filter Regex."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(slots=True)
class RegexFilterRule:
    """Aturan substitusi pola Regular Expression sebelum perbandingan baris."""

    name: str
    pattern: str
    replacement: str = ""
    enabled: bool = True
    description: str = ""


@dataclass(slots=True)
class FilterConfig:
    """Konfigurasi pemfilteran teks untuk mesin diff dan perbandingan folder."""

    ignore_whitespace: bool = False
    ignore_all_whitespace: bool = False
    ignore_blank_lines: bool = False
    ignore_line_endings: bool = True
    ignore_case: bool = False
    regex_rules: list[RegexFilterRule] = field(default_factory=list)


class LinePreProcessor:
    """Mengubah baris mentah menjadi representasi ternormalisasi tanpa merusak teks asli editor."""

    _HORIZONTAL_WS_RE = re.compile(r"[ \t]+")
    _ALL_WS_RE = re.compile(r"\s+")

    def __init__(self, config: FilterConfig | None = None) -> None:
        self.config = config or FilterConfig()
        self._compiled_rules: list[tuple[re.Pattern[str], str]] = []
        self._compile_rules()

    def _compile_rules(self) -> None:
        self._compiled_rules.clear()
        for rule in self.config.regex_rules:
            if not rule.enabled or not rule.pattern:
                continue
            try:
                compiled = re.compile(rule.pattern)
                self._compiled_rules.append((compiled, rule.replacement))
            except re.error:
                continue

    def update_config(self, config: FilterConfig) -> None:
        """Memperbarui konfigurasi filter dan mengompilasi ulang pola Regex."""
        self.config = config
        self._compile_rules()

    def has_active_filters(self) -> bool:
        """Mengembalikan True jika ada opsi normalisasi aktif selain line-endings standar."""
        return bool(
            self.config.ignore_whitespace
            or self.config.ignore_all_whitespace
            or self.config.ignore_blank_lines
            or self.config.ignore_case
            or len(self._compiled_rules) > 0
        )

    @staticmethod
    def split_lines(text: str) -> list[str]:
        """Memecah teks menjadi daftar baris tanpa karakter newline di ujung."""
        if not text:
            return []
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        return normalized.split("\n")

    def normalize_line(self, line: str) -> str:
        """Menerapkan seluruh filter aktif pada satu baris teks."""
        result = line
        if self.config.ignore_line_endings:
            result = result.rstrip("\r\n")

        for pattern, replacement in self._compiled_rules:
            result = pattern.sub(replacement, result)

        if self.config.ignore_case:
            result = result.lower()

        if self.config.ignore_all_whitespace:
            result = self._ALL_WS_RE.sub("", result)
        elif self.config.ignore_whitespace:
            result = self._HORIZONTAL_WS_RE.sub(" ", result).strip()

        if self.config.ignore_blank_lines and result.strip() == "":
            return ""

        return result

    def normalize_lines(self, lines: list[str]) -> list[str]:
        """Menerapkan normalisasi pada seluruh daftar baris."""
        return [self.normalize_line(line) for line in lines]