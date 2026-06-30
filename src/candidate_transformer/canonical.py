"""Canonical candidate schema (the internal Gold-layer record).

This is the fixed shape every source is normalized into *before* the
runtime projection layer reshapes it for output. The projection layer
is the *only* place that may deviate from this schema.

Design notes
------------
* Every field that came from a source carries provenance metadata so
  we can trace it back to its origin and the method used to extract it.
* Confidence is recorded at two granularities:
    - per-field (in `provenance[].confidence`)
    - per-record (`overall_confidence`)
* Unknown / unparseable values become ``None`` (or ``[]`` for lists).
  We never invent values.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, ConfigDict


# ---------------------------------------------------------------------------
# Provenance + confidence
# ---------------------------------------------------------------------------


class Provenance(BaseModel):
    """Where a single field value came from and how it was derived."""

    model_config = ConfigDict(extra="forbid")

    field: str
    source: str  # e.g. "recruiter_csv", "github_api", "resume_pdf"
    method: str  # e.g. "parsed_row", "rest_user", "regex_email", "inferred"
    confidence: float = Field(ge=0.0, le=1.0)
    raw_value: Optional[Any] = None  # original value before normalization
    note: Optional[str] = None  # e.g. "phone could not be normalized"


# ---------------------------------------------------------------------------
# Sub-objects of the canonical profile
# ---------------------------------------------------------------------------


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: Optional[str] = None
    region: Optional[str] = None
    country: Optional[str] = None  # ISO-3166 alpha-2, e.g. "US", "IN"


class Links(BaseModel):
    model_config = ConfigDict(extra="forbid")

    linkedin: Optional[str] = None
    github: Optional[str] = None
    portfolio: Optional[str] = None
    other: list[str] = Field(default_factory=list)


class Skill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str  # canonical name, e.g. "Python", "Amazon Web Services"
    confidence: float = Field(ge=0.0, le=1.0)
    sources: list[str] = Field(default_factory=list)


class Experience(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: Optional[str] = None
    title: Optional[str] = None
    start: Optional[str] = None  # YYYY-MM
    end: Optional[str] = None  # YYYY-MM or "present"
    summary: Optional[str] = None


class Education(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: Optional[str] = None
    degree: Optional[str] = None
    field: Optional[str] = None
    end_year: Optional[int] = None


# ---------------------------------------------------------------------------
# Canonical candidate profile
# ---------------------------------------------------------------------------


class CandidateProfile(BaseModel):
    """The canonical, merged candidate record (Gold layer output).

    Every list field is de-duplicated. Every scalar field that is null
    means "we could not determine this from any source" — never "we
    guessed".
    """

    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    full_name: Optional[str] = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)  # E.164
    location: Optional[Location] = None
    links: Links = Field(default_factory=Links)
    headline: Optional[str] = None
    years_experience: Optional[int] = None
    skills: list[Skill] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)

    # Provenance is per-field, not per-record, so we can answer
    # "where did this phone number come from?" deterministically.
    provenance: list[Provenance] = Field(default_factory=list)
    overall_confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    # The set of source IDs that contributed to this profile. Useful
    # for debugging and for the projection layer.
    source_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Source-record schema (Bronze + Silver share this shape)
# ---------------------------------------------------------------------------


class SourceRecord(BaseModel):
    """A single source's view of a candidate, after Silver-layer
    normalization but *before* Gold-layer merge.

    Bronze ingesters produce a raw payload; Silver normalizers convert
    that raw payload into a ``SourceRecord`` whose fields line up with
    the canonical ``CandidateProfile`` (just unmerged).
    """

    model_config = ConfigDict(extra="forbid")

    source: str  # e.g. "recruiter_csv", "github_api", "resume_pdf"
    source_id: str  # stable id within the source (e.g. row index, github login)
    candidate_id_hint: Optional[str] = None  # email if known, used for matching

    full_name: Optional[str] = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    location: Optional[Location] = None
    links: Links = Field(default_factory=Links)
    headline: Optional[str] = None
    years_experience: Optional[int] = None
    skills: list[Skill] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    provenance: list[Provenance] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
