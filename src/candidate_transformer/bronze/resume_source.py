"""Bronze ingester: Resume files (PDF or DOCX).

Returns one ``BronzeRecord`` per file with the raw extracted text plus
a few lightweight signals (file type, byte size). Heavy parsing
(emails, phones, skills) happens in Silver.

Robustness:
* a corrupted PDF or DOCX is logged and skipped — never raises;
* unknown file extensions are skipped with a warning;
* empty text is allowed (Silver will mark all fields as null).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable

from . import BronzeRecord, Ingester

log = logging.getLogger(__name__)


class ResumeIngester(Ingester):
    source_name = "resume_file"

    def __init__(self, paths: list[str | Path] | str | Path):
        if isinstance(paths, (str, Path)):
            paths = [paths]
        # Expand any directory entries into their files (recursive
        # one level deep — enough for the typical resumes/ folder).
        expanded: list[Path] = []
        for p in paths:
            pp = Path(p)
            if pp.is_dir():
                for child in sorted(pp.iterdir()):
                    if child.is_file():
                        expanded.append(child)
            elif pp.is_file():
                expanded.append(pp)
            else:
                # Non-existent path — keep it so _ingest can log
                # a clear "does not exist" warning.
                expanded.append(pp)
        self.paths = expanded

    def _ingest(self) -> Iterable[BronzeRecord]:
        for path in self.paths:
            if not path.exists():
                log.warning("resume file %s does not exist — skipping", path)
                continue
            if path.is_dir():
                continue

            ext = path.suffix.lower()
            try:
                if ext == ".pdf":
                    text = self._extract_pdf(path)
                elif ext == ".docx":
                    text = self._extract_docx(path)
                elif ext in {".txt", ".md"}:
                    text = path.read_text(encoding="utf-8", errors="replace")
                else:
                    log.warning(
                        "resume %s has unsupported extension %r — skipping",
                        path, ext,
                    )
                    continue
            except Exception as exc:  # noqa: BLE001
                log.warning("failed to extract text from %s — skipping: %s", path, exc)
                continue

            yield BronzeRecord(
                source=self.source_name,
                source_id=f"resume:{path.stem}",
                raw={
                    "file_name": path.name,
                    "file_stem": path.stem,
                    "file_ext": ext,
                    "text": text or "",
                    "byte_size": path.stat().st_size if path.exists() else 0,
                },
            )

    @staticmethod
    def _extract_pdf(path: Path) -> str:
        """Extract text from a PDF, handling single-column AND two-column
        layouts.

        Strategy:
        1. Use ``pdfplumber.extract_words()`` to get word positions.
        2. Detect whether the page has a multi-column layout by looking
           for a horizontal gap in the x0 distribution.
        3. If multi-column, extract each column separately (sorted by
           ``top`` then ``x0``) and concatenate left-to-right.
        4. If single-column (or detection fails), fall back to
           ``extract_text(x_tolerance=1, y_tolerance=1)``.

        This handles resumes from Canva, Overleaf, and design tools
        that use two-column layouts — without these, the text from
        both columns gets interleaved line-by-line and experience
        entries get contaminated with skills text from the other column.
        """
        import pdfplumber

        chunks: list[str] = []
        try:
            with pdfplumber.open(path) as pdf:
                for page in pdf.pages:
                    try:
                        page_text = ResumeIngester._extract_page_text(page)
                    except Exception as exc:  # noqa: BLE001
                        log.debug("page extraction error in %s: %s", path, exc)
                        page_text = ""
                    if page_text:
                        chunks.append(page_text)
        except Exception as exc:  # noqa: BLE001
            log.warning("failed to open PDF %s: %s", path, exc)
            return ""
        return "\n".join(chunks).strip()

    @staticmethod
    def _extract_page_text(page) -> str:
        """Extract text from one PDF page, handling column layouts."""
        words = page.extract_words(x_tolerance=1, y_tolerance=1)
        if not words:
            return page.extract_text(x_tolerance=1, y_tolerance=1) or ""

        page_width = page.width
        # Detect column boundary: find a vertical strip where no word
        # starts. We bin x0 values and look for a wide empty bin in
        # the middle 60% of the page.
        x0_values = sorted(w["x0"] for w in words)
        # Only look at the middle 60% (ignore far-left and far-right margins).
        left_bound = page_width * 0.2
        right_bound = page_width * 0.8
        mid_x0s = [x for x in x0_values if left_bound <= x <= right_bound]

        column_boundary = None
        if len(mid_x0s) >= 2:
            # Find the largest gap between consecutive x0 values.
            max_gap = 0
            max_gap_center = None
            for i in range(1, len(mid_x0s)):
                gap = mid_x0s[i] - mid_x0s[i - 1]
                if gap > max_gap:
                    max_gap = gap
                    max_gap_center = (mid_x0s[i] + mid_x0s[i - 1]) / 2
            # Only treat as multi-column if the gap is significant.
            # Use a lower threshold (5% of page width) to catch resumes
            # with narrower column gaps (common on smaller/cropped pages).
            # Also require that both columns have a reasonable number of
            # words — otherwise a single stray word could trigger a false
            # column split.
            if max_gap_center and max_gap >= page_width * 0.05:
                left_count = sum(1 for w in words if w["x0"] < max_gap_center)
                right_count = sum(1 for w in words if w["x0"] >= max_gap_center)
                # Both columns should have at least 10% of total words.
                total = len(words)
                if total > 0 and left_count >= total * 0.1 and right_count >= total * 0.1:
                    column_boundary = max_gap_center

        if column_boundary is None:
            # Single-column: extract normally.
            return page.extract_text(x_tolerance=1, y_tolerance=1) or ""

        # Multi-column: split words into columns and extract each.
        left_words = [w for w in words if w["x0"] < column_boundary]
        right_words = [w for w in words if w["x0"] >= column_boundary]

        left_text = ResumeIngester._words_to_text(left_words)
        right_text = ResumeIngester._words_to_text(right_words)

        # Left column first (typically the main content: experience,
        # education), then right column (skills, certifications).
        parts = []
        if left_text:
            parts.append(left_text)
        if right_text:
            parts.append(right_text)
        return "\n".join(parts)

    @staticmethod
    def _words_to_text(words: list[dict]) -> str:
        """Convert a list of pdfplumber word dicts into text, grouped
        by line (same ``top`` coordinate) and sorted left-to-right."""
        from collections import defaultdict

        if not words:
            return ""
        # Group by line — round top to nearest 3px to merge nearby lines.
        lines: dict[int, list[dict]] = defaultdict(list)
        for w in words:
            key = round(w["top"] / 3) * 3
            lines[key].append(w)

        out_lines: list[str] = []
        for top in sorted(lines.keys()):
            ws = sorted(lines[top], key=lambda w: w["x0"])
            line = " ".join(w["text"] for w in ws)
            out_lines.append(line)
        return "\n".join(out_lines)

    @staticmethod
    def _extract_docx(path: Path) -> str:
        from docx import Document

        doc = Document(str(path))
        parts: list[str] = []
        for para in doc.paragraphs:
            if para.text:
                parts.append(para.text)
        # Tables in DOCX resumes often hold experience/education.
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts).strip()
