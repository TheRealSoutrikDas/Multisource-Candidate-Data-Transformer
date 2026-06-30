"""Bronze layer: raw ingestion from heterogeneous sources.

Each ingester reads one source type *as-is* and returns a raw payload
wrapped in a ``BronzeRecord``. Bronze performs NO normalization — its
job is to be robust:

* a missing file / unreachable URL / unparseable row is logged and
  skipped, never raised;
* every successfully-ingested record carries its source id and source
  type so Silver can attach provenance later.

The base class enforces a uniform interface so the pipeline can drive
all sources the same way.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterable

log = logging.getLogger(__name__)


@dataclass
class BronzeRecord:
    """A raw, un-normalized record from a single source."""

    source: str  # e.g. "recruiter_csv", "github_api", "resume_pdf"
    source_id: str  # stable id within source (row idx, github login, file stem)
    raw: dict[str, Any]  # the raw payload, shape is source-specific
    warnings: list[str] = field(default_factory=list)


class Ingester(ABC):
    """Base class for all Bronze ingesters.

    Subclasses implement :meth:`_ingest` and may raise any exception
    — the public :meth:`ingest` wrapper turns failures into warnings
    and skips the offending record. This is the key robustness gate:
    one bad row must not crash the run.
    """

    source_name: str = "base"

    @abstractmethod
    def _ingest(self) -> Iterable[BronzeRecord]:
        """Yield raw records. Implementations may raise freely."""

    def ingest(self) -> list[BronzeRecord]:
        """Public entry point. Never raises — logs and continues."""
        out: list[BronzeRecord] = []
        try:
            for rec in self._ingest():
                out.append(rec)
        except Exception as exc:  # noqa: BLE001 — Bronze must not crash
            log.warning(
                "bronze ingester %s failed mid-stream: %s — %d records kept",
                self.source_name,
                exc,
                len(out),
            )
        return out
