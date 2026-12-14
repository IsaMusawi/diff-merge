"""Comparison filter configuration and line normalization utilities."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def validate_regex(pattern: str) -> tuple[bool, str]:
    """Validate a regular expression string.

    Returns:
        Tuple of (is_valid, error_message).
    """
    if not pattern:
        return False, "Pattern cannot be empty."
    try:
        re.compile(pattern)
        return True, ""
    except re.error as exc:
        return False, str(exc)


@dataclass(slots=True)
class FilterConfig:
    """Configuration rules controlling how lines are normalized prior to diffing."""

    ignore_whitespace: bool = False
    ignore_eol: bool = True
    ignore_case: bool = False
    regex_patterns: list[str] = field(default_factory=list)

    def active_rule_count(self) -> int:
        """Count enabled comparison filters."""
        count = 0
        if self.ignore_whitespace:
            count += 1
        if self.ignore_eol:
            count += 1
        if self.ignore_case:
            count += 1
        count += len([p for p in self.regex_patterns if p.strip()])
        return count

    def to_dict(self) -> dict[str, object]:
        """Serialize configuration to a JSON-compatible dictionary."""
        return {
            "ignore_whitespace": self.ignore_whitespace,
            "ignore_eol": self.ignore_eol,
            "ignore_case": self.ignore_case,
            "regex_patterns": list(self.regex_patterns),
        }

    @classmethod
    def from_dict(cls, data: dict[str, object] | None) -> FilterConfig:
        """Deserialize configuration from a dictionary."""
        if not data:
            return cls()
        raw_patterns = data.get("regex_patterns", [])
        patterns = [str(p) for p in raw_patterns] if isinstance(raw_patterns, list) else []
        return cls(
            ignore_whitespace=bool(data.get("ignore_whitespace", False)),
            ignore_eol=bool(data.get("ignore_eol", True)),
            ignore_case=bool(data.get("ignore_case", False)),
            regex_patterns=patterns,
        )


class LineNormalizer:
    """Applies whitespace, EOL, case, and regex ignore rules to text lines."""

    _WS_RUN_RE = re.compile(r"[ \t]+")

    def __init__(self, config: FilterConfig | None = None) -> None:
        self.config = config or FilterConfig()
        self._compiled_patterns: list[re.Pattern[str]] = []
        self._compile_patterns()

    def _compile_patterns(self) -> None:
        self._compiled_patterns.clear()
        for raw in self.config.regex_patterns:
            if not raw:
                continue
            try:
                self._compiled_patterns.append(re.compile(raw))
            except re.error:
                # Ignore malformed patterns defensively; UI validates before saving.
                continue

    @staticmethod
    def detect_eol(text: str) -> str:
        """Detect the dominant line ending in a text buffer ('CRLF' or 'LF')."""
        crlf_count = text.count("\r\n")
        lf_count = text.count("\n") - crlf_count
        if crlf_count > 0 and crlf_count >= lf_count:
            return "CRLF"
        return "LF"

    @staticmethod
    def split_lines(text: str) -> list[str]:
        """Split text into raw lines without trailing newline characters."""
        if not text:
            return []
        return text.splitlines()

    def normalize_line(self, raw_line: str, eol_marker: str = "LF") -> str:
        """Transform a raw line according to active FilterConfig rules.

        The returned string is used strictly for diff matching; original text
        is always preserved for display and merging.
        """
        result = raw_line

        for pattern in self._compiled_patterns:
            result = pattern.sub("", result)

        if self.config.ignore_whitespace:
            result = self._WS_RUN_RE.sub(" ", result).strip()

        if self.config.ignore_case:
            result = result.lower()

        if not self.config.ignore_eol:
            result = f"{result}\x00{eol_marker}"

        return result

    def normalize_lines(self, lines: list[str], eol_marker: str = "LF") -> list[str]:
        """Normalize a sequence of lines."""
        return [self.normalize_line(line, eol_marker=eol_marker) for line in lines]
