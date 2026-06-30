"""Pipeline orchestrator.

Drives the medallion flow end-to-end:

    Bronze (ingest) → Silver (normalize) → Gold (match + merge)
        → Projection (apply config) → Validate → Emit

Every layer is wrapped in try/except so a failure in any single
source or any single record degrades gracefully — the pipeline
returns whatever it could produce, with warnings logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bronze import BronzeRecord, Ingester
from .bronze.csv_source import RecruiterCSVIngester
from .bronze.github_source import GitHubIngester
from .bronze.resume_source import ResumeIngester
from .canonical import CandidateProfile, SourceRecord
from .config import OutputConfig, default_config
from .gold.matcher import cluster_records
from .gold.merger import merge_all
from .projection import project_many
from .projection.validator import validate_many
from .silver import SourceRecord as SilverSourceRecord  # alias
from .silver.csv_normalizer import normalize_csv_record
from .silver.github_normalizer import normalize_github_record
from .silver.resume_normalizer import normalize_resume_record

log = logging.getLogger(__name__)


@dataclass
class PipelineInputs:
    """User-facing input bundle. All fields are optional — the pipeline
    runs with whatever is provided."""

    recruiter_csv: str | Path | None = None
    github_urls: list[str] | str | Path | None = None
    resume_paths: list[str | Path] | str | Path | None = None
    github_token: str | None = None


@dataclass
class PipelineResult:
    """The full result of a pipeline run, including diagnostics."""

    profiles: list[CandidateProfile]
    projected: list[dict[str, Any]]
    bronze_count: int = 0
    silver_count: int = 0
    gold_count: int = 0
    source_warnings: list[str] = field(default_factory=list)
    config_used: OutputConfig | None = None


class CandidateTransformerPipeline:
    """The end-to-end pipeline."""

    def __init__(self, inputs: PipelineInputs, config: OutputConfig | None = None):
        self.inputs = inputs
        self.config = config or default_config()
        self._warnings: list[str] = []

    # ------------------------------------------------------------------
    # Bronze
    # ------------------------------------------------------------------

    def _build_bronze(self) -> list[BronzeRecord]:
        ingesters: list[Ingester] = []
        if self.inputs.recruiter_csv:
            ingesters.append(RecruiterCSVIngester(self.inputs.recruiter_csv))
        if self.inputs.github_urls:
            ingesters.append(
                GitHubIngester(self.inputs.github_urls, token=self.inputs.github_token)
            )
        if self.inputs.resume_paths:
            ingesters.append(ResumeIngester(self.inputs.resume_paths))

        all_records: list[BronzeRecord] = []
        for ing in ingesters:
            try:
                recs = ing.ingest()
                log.info("bronze: %s → %d records", ing.source_name, len(recs))
                for r in recs:
                    if r.warnings:
                        self._warnings.extend(
                            f"[{r.source}:{r.source_id}] {w}" for w in r.warnings
                        )
                all_records.extend(recs)
            except Exception as exc:  # noqa: BLE001
                msg = f"bronze ingester {ing.source_name} failed entirely: {exc}"
                log.error(msg)
                self._warnings.append(msg)
        return all_records

    # ------------------------------------------------------------------
    # Silver
    # ------------------------------------------------------------------

    def _normalize_one(self, bronze: BronzeRecord) -> SourceRecord | None:
        try:
            if bronze.source == "recruiter_csv":
                return normalize_csv_record(bronze)
            if bronze.source == "github_api":
                return normalize_github_record(bronze)
            if bronze.source == "resume_file":
                return normalize_resume_record(bronze)
            log.warning("unknown source %r — skipping", bronze.source)
            return None
        except Exception as exc:  # noqa: BLE001
            msg = f"silver: failed to normalize {bronze.source}:{bronze.source_id}: {exc}"
            log.error(msg)
            self._warnings.append(msg)
            return None

    def _build_silver(self, bronze_records: list[BronzeRecord]) -> list[SourceRecord]:
        out: list[SourceRecord] = []
        for b in bronze_records:
            rec = self._normalize_one(b)
            if rec is not None:
                out.append(rec)
        log.info("silver: %d records normalized", len(out))
        return out

    # ------------------------------------------------------------------
    # Gold
    # ------------------------------------------------------------------

    def _build_gold(self, silver: list[SourceRecord]) -> list[CandidateProfile]:
        clusters = cluster_records(silver)
        log.info("gold: %d clusters from %d silver records", len(clusters), len(silver))
        profiles = merge_all(clusters)
        log.info("gold: %d profiles merged", len(profiles))
        return profiles

    # ------------------------------------------------------------------
    # Projection + validation
    # ------------------------------------------------------------------

    def _project_and_validate(
        self, profiles: list[CandidateProfile]
    ) -> list[dict[str, Any]]:
        projected = project_many(profiles, self.config)
        try:
            validate_many(projected, self.config)
        except Exception as exc:  # noqa: BLE001
            msg = f"projection validation failed: {exc}"
            log.error(msg)
            self._warnings.append(msg)
            # We still return the projected output — the caller can
            # decide what to do with invalid docs. Better to be honest
            # than to silently drop them.
        return projected

    # ------------------------------------------------------------------
    # Run
    # ------------------------------------------------------------------

    def run(self) -> PipelineResult:
        bronze = self._build_bronze()
        silver = self._build_silver(bronze)
        profiles = self._build_gold(silver)
        projected = self._project_and_validate(profiles)
        return PipelineResult(
            profiles=profiles,
            projected=projected,
            bronze_count=len(bronze),
            silver_count=len(silver),
            gold_count=len(profiles),
            source_warnings=list(self._warnings),
            config_used=self.config,
        )
