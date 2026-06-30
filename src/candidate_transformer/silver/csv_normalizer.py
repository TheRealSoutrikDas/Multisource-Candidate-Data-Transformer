"""Silver normalizer for the Recruiter CSV source.

Takes a ``BronzeRecord`` whose ``raw`` dict has the CSV column names
(``name``, ``email``, ``phone``, ``current_company``, ``title``,
``location``, ``linkedin``, ``github``) and produces a ``SourceRecord``
aligned with the canonical schema.
"""

from __future__ import annotations

import logging

from ..bronze import BronzeRecord
from . import (
    SourceRecord, Skill, Location, Links, Experience,
    normalize_email, normalize_phone, normalize_name, normalize_country,
    make_provenance,
)

log = logging.getLogger(__name__)


# Source priority — used by Gold when resolving conflicts.
SOURCE_CONFIDENCE = 0.9  # CSV is recruiter-vetted, so high confidence


def normalize_csv_record(bronze: BronzeRecord) -> SourceRecord:
    raw = bronze.raw
    source = bronze.source
    sid = bronze.source_id

    provenance: list = []
    warnings = list(bronze.warnings)

    # --- Name -----------------------------------------------------------
    name_raw = raw.get("name")
    full_name = normalize_name(name_raw)
    if full_name:
        provenance.append(make_provenance(
            field="full_name", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=name_raw,
        ))

    # --- Email ----------------------------------------------------------
    email_raw = raw.get("email")
    email = normalize_email(email_raw)
    if email:
        provenance.append(make_provenance(
            field="emails", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=email_raw,
        ))
    elif email_raw:
        warnings.append(f"email could not be normalized: {email_raw!r}")
        provenance.append(make_provenance(
            field="emails", source=source, method="csv_row",
            confidence=0.0, raw_value=email_raw,
            note="email failed validation",
        ))

    # --- Phone ----------------------------------------------------------
    phone_raw = raw.get("phone")
    # Default region is unknown for CSV; if no country code is present
    # phonenumbers will likely fail. That's OK — it becomes null.
    phone = normalize_phone(phone_raw) if phone_raw else None
    if phone:
        provenance.append(make_provenance(
            field="phones", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=phone_raw,
        ))
    elif phone_raw:
        warnings.append(f"phone could not be normalized to E.164: {phone_raw!r}")
        provenance.append(make_provenance(
            field="phones", source=source, method="csv_row",
            confidence=0.0, raw_value=phone_raw,
            note="phone not E.164-normalizable without region",
        ))

    # --- Headline (from title) -----------------------------------------
    title_raw = raw.get("title")
    headline = normalize_name(title_raw)
    if headline:
        provenance.append(make_provenance(
            field="headline", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=title_raw,
        ))

    # --- Current company → experience ---------------------------------
    company_raw = raw.get("current_company")
    experience: list[Experience] = []
    if company_raw:
        experience.append(Experience(
            company=normalize_name(company_raw),
            title=headline,
            start=None, end="present",
            summary=None,
        ))
        provenance.append(make_provenance(
            field="experience", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=company_raw,
        ))

    # --- Location (best-effort single-string) --------------------------
    location_raw = raw.get("location")
    location: Location | None = None
    if location_raw:
        # Try to split "City, Region, Country" — last token is country.
        parts = [p.strip() for p in location_raw.split(",") if p.strip()]
        country = None
        if parts:
            country = normalize_country(parts[-1])
        city = parts[0] if parts else None
        if len(parts) > 2:
            # "City, Region, Country" — middle token is the region.
            region = parts[1]
        elif len(parts) == 2:
            # "City, X" — X was already consumed as country above (if
            # recognized). Only fall back to treating it as region when
            # it wasn't a recognizable country, so region never just
            # duplicates country.
            region = None if country else parts[1]
        else:
            region = None
        location = Location(city=city, region=region, country=country)
        provenance.append(make_provenance(
            field="location", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=location_raw,
            note=None if country else "country not recognized",
        ))

    # --- Links ----------------------------------------------------------
    links = Links()
    li = raw.get("linkedin")
    gh = raw.get("github")
    if li:
        links.linkedin = li.strip()
        provenance.append(make_provenance(
            field="links.linkedin", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=li,
        ))
    if gh:
        links.github = gh.strip()
        provenance.append(make_provenance(
            field="links.github", source=source, method="csv_row",
            confidence=SOURCE_CONFIDENCE, raw_value=gh,
        ))

    return SourceRecord(
        source=source,
        source_id=sid,
        candidate_id_hint=email,
        full_name=full_name,
        emails=[email] if email else [],
        phones=[phone] if phone else [],
        location=location,
        links=links,
        headline=headline,
        years_experience=None,
        skills=[],  # CSV has no skills
        experience=experience,
        education=[],
        provenance=provenance,
        confidence=SOURCE_CONFIDENCE,
    )
