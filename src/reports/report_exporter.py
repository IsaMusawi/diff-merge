"""Generator laporan mandiri dalam format HTML, HTML Slideshow interaktif, XML, dan UNIX diff."""

from __future__ import annotations

import datetime
import difflib
import html
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from src.core.diff_engine import (
    DiffHunk,
    DiffOpType,
    InlineSpan,
    MergeConflictStatus,
    ThreeWayDiffResult,
    TwoWayDiffResult,
)
from src.core.filters import LinePreProcessor


class ReportExporter:
    """Mengekspor hasil perbandingan Two-Way maupun Three-Way ke berbagai format standar."""

    @staticmethod
    def _timestamp_utc() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    @staticmethod
    def _render_line_with_spans(line: str, spans: list[InlineSpan] | None, css_class: str) -> str:
        """Merender satu baris teks dengan tag <mark> untuk karakter spesifik yang berubah."""
        if not line:
            return "&nbsp;"
        if not spans:
            return html.escape(line)

        parts: list[str] = []
        cursor = 0
        for sp in sorted(spans, key=lambda item: item.start):
            s = max(cursor, min(len(line), sp.start))
            e = max(s, min(len(line), sp.end))
            if s > cursor:
                parts.append(html.escape(line[cursor:s]))
            if e > s:
                parts.append(f'<mark class="{css_class}">{html.escape(line[s:e])}</mark>')
            cursor = e
        if cursor < len(line):
            parts.append(html.escape(line[cursor:]))
        return "".join(parts)

    def export_unified_diff(
        self,
        left_text: str,
        right_text: str,
        left_label: str = "Source (Left)",
        right_label: str = "Target (Right)",
        context_lines: int = 3,
        output_path: str | Path | None = None,
    ) -> str:
        """Menghasilkan keluaran standar UNIX unified diff."""
        left_lines = [line + "\n" for line in LinePreProcessor.split_lines(left_text)]
        right_lines = [line + "\n" for line in LinePreProcessor.split_lines(right_text)]

        diff_iter = difflib.unified_diff(
            left_lines,
            right_lines,
            fromfile=left_label,
            tofile=right_label,
            n=context_lines,
        )
        content = "".join(diff_iter)
        if not content:
            content = f"--- {left_label}\n+++ {right_label}\n@@ No differences found @@\n"

        if output_path is not None:
            Path(output_path).write_text(content, encoding="utf-8")
        return content

    def export_xml(
        self,
        diff_result: TwoWayDiffResult,
        left_label: str = "Left",
        right_label: str = "Right",
        output_path: str | Path | None = None,
    ) -> str:
        """Menghasilkan laporan terstruktur dalam format XML."""
        root = ET.Element(
            "PyMergeReport",
            attrib={
                "mode": "two_way",
                "generated_at": self._timestamp_utc(),
                "left_source": left_label,
                "right_source": right_label,
            },
        )

        stats_el = ET.SubElement(root, "Statistics")
        for key, val in diff_result.stats.items():
            ET.SubElement(stats_el, "Metric", attrib={"name": key, "value": str(val)})

        hunks_el = ET.SubElement(root, "Hunks", attrib={"count": str(len(diff_result.hunks))})
        for hunk in diff_result.hunks:
            h_el = ET.SubElement(
                hunks_el,
                "Hunk",
                attrib={
                    "id": str(hunk.hunk_id),
                    "operation": hunk.op.value,
                    "left_start": str(hunk.left_start + 1),
                    "left_end": str(hunk.left_end),
                    "right_start": str(hunk.right_start + 1),
                    "right_end": str(hunk.right_end),
                },
            )
            left_side = ET.SubElement(h_el, "LeftLines")
            for idx, text in enumerate(hunk.left_lines):
                line_el = ET.SubElement(left_side, "Line", attrib={"number": str(hunk.left_start + idx + 1)})
                line_el.text = text

            right_side = ET.SubElement(h_el, "RightLines")
            for idx, text in enumerate(hunk.right_lines):
                line_el = ET.SubElement(right_side, "Line", attrib={"number": str(hunk.right_start + idx + 1)})
                line_el.text = text

        ET.indent(root, space="  ")
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

        if output_path is not None:
            Path(output_path).write_text(xml_str, encoding="utf-8")
        return xml_str

    def export_html(
        self,
        diff_result: TwoWayDiffResult | ThreeWayDiffResult,
        left_label: str = "Left",
        right_label: str = "Right",
        center_label: str = "Common Ancestor",
        output_path: str | Path | None = None,
    ) -> str:
        """Menghasilkan laporan HTML mandiri berdampingan lengkap dengan inline highlight."""
        is_three_way = isinstance(diff_result, ThreeWayDiffResult)
        rows_html: list[str] = []

        if isinstance(diff_result, TwoWayDiffResult):
            for hunk in diff_result.hunks:
                row_cls = f"op-{hunk.op.value}"
                max_len = max(len(hunk.left_lines), len(hunk.right_lines))
                for idx in range(max_len):
                    has_l = idx < len(hunk.left_lines)
                    has_r = idx < len(hunk.right_lines)
                    l_num = str(hunk.left_start + idx + 1) if has_l else ""
                    r_num = str(hunk.right_start + idx + 1) if has_r else ""

                    l_html = (
                        self._render_line_with_spans(
                            hunk.left_lines[idx],
                            hunk.inline_left.get(idx),
                            "inline-del",
                        )
                        if has_l
                        else "&nbsp;"
                    )
                    r_html = (
                        self._render_line_with_spans(
                            hunk.right_lines[idx],
                            hunk.inline_right.get(idx),
                            "inline-ins",
                        )
                        if has_r
                        else "&nbsp;"
                    )

                    l_cell_cls = row_cls if has_l else "empty-pad"
                    r_cell_cls = row_cls if has_r else "empty-pad"
                    rows_html.append(
                        f"<tr>"
                        f'<td class="ln">{l_num}</td><td class="code {l_cell_cls}">{l_html}</td>'
                        f'<td class="ln">{r_num}</td><td class="code {r_cell_cls}">{r_html}</td>'
                        f"</tr>"
                    )
        else:
            for hunk in diff_result.hunks:
                status_cls = f"st-{hunk.status.value}"
                max_len = max(len(hunk.left_lines), len(hunk.base_lines), len(hunk.right_lines))
                for idx in range(max_len):
                    has_l = idx < len(hunk.left_lines)
                    has_b = idx < len(hunk.base_lines)
                    has_r = idx < len(hunk.right_lines)

                    l_num = str(hunk.left_start + idx + 1) if has_l else ""
                    b_num = str(hunk.base_start + idx + 1) if has_b else ""
                    r_num = str(hunk.right_start + idx + 1) if has_r else ""

                    l_html = (
                        self._render_line_with_spans(
                            hunk.left_lines[idx], hunk.inline_left.get(idx), "inline-del"
                        )
                        if has_l
                        else "&nbsp;"
                    )
                    b_html = html.escape(hunk.base_lines[idx]) if (has_b and hunk.base_lines[idx]) else "&nbsp;"
                    r_html = (
                        self._render_line_with_spans(
                            hunk.right_lines[idx], hunk.inline_right.get(idx), "inline-ins"
                        )
                        if has_r
                        else "&nbsp;"
                    )
                    rows_html.append(
                        f"<tr>"
                        f'<td class="ln">{l_num}</td><td class="code {status_cls if has_l else "empty-pad"}">{l_html}</td>'
                        f'<td class="ln">{b_num}</td><td class="code {status_cls if has_b else "empty-pad"}">{b_html}</td>'
                        f'<td class="ln">{r_num}</td><td class="code {status_cls if has_r else "empty-pad"}">{r_html}</td>'
                        f"</tr>"
                    )

        badges = " ".join(
            f'<span class="badge">{html.escape(k.replace("_", " ").title())}: <strong>{v}</strong></span>'
            for k, v in diff_result.stats.items()
        )

        if is_three_way:
            thead = (
                f"<tr>"
                f'<th class="ln">#</th><th>{html.escape(left_label)} (Left)</th>'
                f'<th class="ln">#</th><th>{html.escape(center_label)} (Ancestor)</th>'
                f'<th class="ln">#</th><th>{html.escape(right_label)} (Right)</th>'
                f"</tr>"
            )
        else:
            thead = (
                f"<tr>"
                f'<th class="ln">#</th><th>{html.escape(left_label)}</th>'
                f'<th class="ln">#</th><th>{html.escape(right_label)}</th>'
                f"</tr>"
            )

        document_html = f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>PyMerge Studio — Comparison Report</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #12151c; color: #e6edf3; }}
  header {{ background: #1a202c; padding: 16px 24px; border-bottom: 1px solid #2d3748; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  h1 {{ margin: 0; font-size: 18px; color: #63b3ed; }}
  .meta {{ font-size: 12px; color: #a0aec0; }}
  .badges {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .badge {{ background: #2d3748; padding: 4px 10px; border-radius: 999px; font-size: 12px; }}
  table.diff {{ width: 100%; border-collapse: collapse; font-family: Consolas, "Cascadia Code", monospace; font-size: 12.5px; table-layout: fixed; }}
  table.diff th {{ background: #1e2533; color: #cbd5e0; text-align: left; padding: 8px 10px; border-bottom: 1px solid #2d3748; position: sticky; top: 0; }}
  table.diff th.ln, table.diff td.ln {{ width: 46px; text-align: right; padding: 2px 8px; color: #718096; background: #161b24; user-select: none; border-right: 1px solid #252c3a; }}
  table.diff td.code {{ padding: 2px 10px; white-space: pre-wrap; word-break: break-all; vertical-align: top; border-right: 1px solid #252c3a; }}
  .op-delete, .st-left_only {{ background: rgba(244, 63, 94, 0.16); }}
  .op-insert, .st-right_only {{ background: rgba(16, 185, 129, 0.16); }}
  .op-replace, .st-both_identical {{ background: rgba(99, 102, 241, 0.18); }}
  .st-conflict {{ background: rgba(239, 68, 68, 0.28); }}
  .empty-pad {{ background: #141821; }}
  mark.inline-del {{ background: rgba(244, 63, 94, 0.48); color: #fff; border-radius: 2px; padding: 0 1px; }}
  mark.inline-ins {{ background: rgba(16, 185, 129, 0.48); color: #fff; border-radius: 2px; padding: 0 1px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>PyMerge Studio — Comparison Report</h1>
    <div class="meta">Generated: {self._timestamp_utc()}</div>
  </div>
  <div class="badges">{badges}</div>
</header>
<table class="diff">
  <thead>{thead}</thead>
  <tbody>
    {"".join(rows_html)}
  </tbody>
</table>
</body>
</html>
"""
        if output_path is not None:
            Path(output_path).write_text(document_html, encoding="utf-8")
        return document_html

    def export_html_slideshow(
        self,
        diff_result: TwoWayDiffResult,
        left_label: str = "Left",
        right_label: str = "Right",
        output_path: str | Path | None = None,
    ) -> str:
        """Menghasilkan laporan HTML Slideshow interaktif (satu slide per blok perubahan)."""
        change_hunks: list[DiffHunk] = [h for h in diff_result.hunks if h.op != DiffOpType.EQUAL]
        slides_payload: list[dict[str, object]] = []

        for idx, hunk in enumerate(change_hunks, start=1):
            max_len = max(len(hunk.left_lines), len(hunk.right_lines))
            slide_rows: list[str] = []
            for r_i in range(max_len):
                has_l = r_i < len(hunk.left_lines)
                has_r = r_i < len(hunk.right_lines)
                l_num = str(hunk.left_start + r_i + 1) if has_l else ""
                r_num = str(hunk.right_start + r_i + 1) if has_r else ""
                l_html = (
                    self._render_line_with_spans(hunk.left_lines[r_i], hunk.inline_left.get(r_i), "inline-del")
                    if has_l
                    else "&nbsp;"
                )
                r_html = (
                    self._render_line_with_spans(hunk.right_lines[r_i], hunk.inline_right.get(r_i), "inline-ins")
                    if has_r
                    else "&nbsp;"
                )
                row_cls = f"op-{hunk.op.value}"
                slide_rows.append(
                    f"<tr>"
                    f'<td class="ln">{l_num}</td><td class="code {row_cls if has_l else "empty-pad"}">{l_html}</td>'
                    f'<td class="ln">{r_num}</td><td class="code {row_cls if has_r else "empty-pad"}">{r_html}</td>'
                    f"</tr>"
                )

            slides_payload.append(
                {
                    "index": idx,
                    "op": hunk.op.value.upper(),
                    "summary": (
                        f"Change #{idx} ({hunk.op.value.upper()}) — "
                        f"Left L{hunk.left_start + 1}..{hunk.left_end} ↔ Right L{hunk.right_start + 1}..{hunk.right_end}"
                    ),
                    "tbody": "".join(slide_rows),
                }
            )

        if not slides_payload:
            slides_payload.append(
                {
                    "index": 1,
                    "op": "EQUAL",
                    "summary": "No differences detected between files.",
                    "tbody": '<tr><td colspan="4" style="padding:24px;text-align:center;">Files are identical.</td></tr>',
                }
            )

        slides_json = json.dumps(slides_payload, ensure_ascii=False)

        slideshow_html = f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>PyMerge Studio — Interactive Diff Slideshow</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #0f131a; color: #edf2f7; display: flex; flex-direction: column; height: 100vh; }}
  .topbar {{ background: #1a202c; padding: 14px 22px; border-bottom: 1px solid #2d3748; display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
  .controls {{ display: flex; align-items: center; gap: 10px; }}
  button {{ background: #2b6cb0; color: #fff; border: none; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  button:disabled {{ opacity: 0.4; cursor: not-allowed; }}
  select {{ background: #2d3748; color: #fff; border: 1px solid #4a5568; padding: 6px 10px; border-radius: 6px; }}
  .slide-meta {{ padding: 12px 22px; background: #161b26; border-bottom: 1px solid #252c3a; font-size: 14px; font-weight: 600; color: #90cdf4; }}
  .stage {{ flex: 1; overflow: auto; padding: 16px 22px; }}
  table.diff {{ width: 100%; border-collapse: collapse; font-family: Consolas, monospace; font-size: 13px; table-layout: fixed; border: 1px solid #2d3748; }}
  table.diff th {{ background: #1e2533; padding: 8px 10px; text-align: left; border-bottom: 1px solid #2d3748; }}
  table.diff th.ln, table.diff td.ln {{ width: 48px; text-align: right; padding: 4px 8px; color: #718096; background: #161b24; border-right: 1px solid #252c3a; }}
  table.diff td.code {{ padding: 4px 10px; white-space: pre-wrap; word-break: break-all; border-right: 1px solid #252c3a; }}
  .op-delete {{ background: rgba(244, 63, 94, 0.18); }}
  .op-insert {{ background: rgba(16, 185, 129, 0.18); }}
  .op-replace {{ background: rgba(99, 102, 241, 0.20); }}
  .empty-pad {{ background: #141821; }}
  mark.inline-del {{ background: rgba(244, 63, 94, 0.52); color: #fff; border-radius: 2px; }}
  mark.inline-ins {{ background: rgba(16, 185, 129, 0.52); color: #fff; border-radius: 2px; }}
</style>
</head>
<body>
<div class="topbar">
  <div><strong>PyMerge Studio</strong> — Interactive Change Slideshow</div>
  <div class="controls">
    <button id="prevBtn" onclick="stepSlide(-1)">← Previous</button>
    <select id="slideSelect" onchange="goToSlide(parseInt(this.value, 10))"></select>
    <button id="nextBtn" onclick="stepSlide(1)">Next →</button>
  </div>
</div>
<div class="slide-meta" id="slideTitle"></div>
<div class="stage">
  <table class="diff">
    <thead>
      <tr>
        <th class="ln">#</th><th>{html.escape(left_label)}</th>
        <th class="ln">#</th><th>{html.escape(right_label)}</th>
      </tr>
    </thead>
    <tbody id="slideBody"></tbody>
  </table>
</div>
<script>
  const SLIDES = {slides_json};
  let currentIdx = 0;

  const selectEl = document.getElementById("slideSelect");
  SLIDES.forEach((s, idx) => {{
    const opt = document.createElement("option");
    opt.value = String(idx);
    opt.textContent = `Slide ${{idx + 1}} / ${{SLIDES.length}} [${{s.op}}]`;
    selectEl.appendChild(opt);
  }});

  function renderSlide() {{
    const slide = SLIDES[currentIdx];
    document.getElementById("slideTitle").textContent = slide.summary;
    document.getElementById("slideBody").innerHTML = slide.tbody;
    selectEl.value = String(currentIdx);
    document.getElementById("prevBtn").disabled = currentIdx === 0;
    document.getElementById("nextBtn").disabled = currentIdx >= SLIDES.length - 1;
  }}

  function stepSlide(delta) {{
    const target = currentIdx + delta;
    if (target >= 0 && target < SLIDES.length) {{
      currentIdx = target;
      renderSlide();
    }}
  }}

  function goToSlide(idx) {{
    if (idx >= 0 && idx < SLIDES.length) {{
      currentIdx = idx;
      renderSlide();
    }}
  }}

  document.addEventListener("keydown", (ev) => {{
    if (ev.key === "ArrowLeft") stepSlide(-1);
    if (ev.key === "ArrowRight") stepSlide(1);
  }});

  renderSlide();
</script>
</body>
</html>
"""
        if output_path is not None:
            Path(output_path).write_text(slideshow_html, encoding="utf-8")
        return slideshow_html