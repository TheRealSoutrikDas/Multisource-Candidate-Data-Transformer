"""Bronze ingester: Recruiter CSV export.

Expected columns (case-insensitive, whitespace-tolerant):
    name, email, phone, current_company, title

Any subset is fine — missing columns become empty strings. Rows with
no email AND no name are skipped (we cannot match them later).
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Iterable

from . import BronzeRecord, Ingester

log = logging.getLogger(__name__)


# Map a wide variety of header spellings to our canonical column names.
COLUMN_ALIASES: dict[str, str] = {
    "name": "name",
    "full_name": "name",
    "fullname": "name",
    "candidate_name": "name",
    "email": "email",
    "email_address": "email",
    "e_mail": "email",
    "phone": "phone",
    "phone_number": "phone",
    "mobile": "phone",
    "telephone": "phone",
    "current_company": "current_company",
    "company": "current_company",
    "current_employer": "current_company",
    "title": "title",
    "job_title": "title",
    "current_title": "title",
    "headline": "title",
    "location": "location",
    "city": "location",
    "linkedin": "linkedin",
    "linkedin_url": "linkedin",
    "github": "github",
    "github_url": "github",
}


class RecruiterCSVIngester(Ingester):
    source_name = "recruiter_csv"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _ingest(self) -> Iterable[BronzeRecord]:
        if not self.path.exists():
            log.warning("recruiter CSV not found at %s — skipping source", self.path)
            return

        with self.path.open("r", encoding="utf-8-sig", newline="") as fh:
            # Sniff the dialect so we tolerate commas / semicolons / tabs.
            sample = fh.read(4096)
            fh.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel  # safe fallback

            reader = csv.DictReader(fh, dialect=dialect)
            if not reader.fieldnames:
                log.warning("recruiter CSV %s has no header row — skipping", self.path)
                return

            # Normalize header names.
            col_map = {
                (raw or "").strip().lower().replace(" ", "_"): raw
                for raw in reader.fieldnames
            }

            for idx, row in enumerate(reader, start=1):
                try:
                    normalized: dict[str, str] = {}
                    for alias, canonical in COLUMN_ALIASES.items():
                        if alias in col_map:
                            raw_val = row.get(col_map[alias])
                            if raw_val is not None and raw_val.strip():
                                normalized[canonical] = raw_val.strip()

                    if not normalized.get("name") and not normalized.get("email"):
                        log.info(
                            "recruiter CSV row %d has no name and no email — skipping",
                            idx,
                        )
                        continue

                    yield BronzeRecord(
                        source=self.source_name,
                        source_id=f"csv_row_{idx}",
                        raw=normalized,
                    )
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "recruiter CSV row %d failed to parse: %s — skipping",
                        idx,
                        exc,
                    )
                    continue
