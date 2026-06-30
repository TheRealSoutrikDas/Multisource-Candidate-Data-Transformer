"""Silver normalizer for the GitHub API source.

GitHub gives us: name, bio, company, location, blog, languages across
repos. We treat:
* ``name``  → full_name (often null; falls back to login elsewhere)
* ``bio``   → headline
* ``company`` → current experience row
* ``location`` → location (city/region/country heuristic)
* ``languages`` → skills (high confidence — derived from real repos)
* ``html_url`` → links.github
"""

from __future__ import annotations

import logging

from ..bronze import BronzeRecord
from . import (
    SourceRecord, Skill, Location, Links, Experience,
    normalize_name, normalize_country, canonicalize_skills,
    make_provenance,
)

log = logging.getLogger(__name__)

SOURCE_CONFIDENCE = 0.7  # GitHub profile data is user-entered; medium-high


def normalize_github_record(bronze: BronzeRecord) -> SourceRecord:
    raw = bronze.raw
    source = bronze.source
    sid = bronze.source_id
    provenance: list = []

    login = raw.get("login") or ""
    name_raw = raw.get("name")
    full_name = normalize_name(name_raw) if name_raw else None
    if full_name:
        provenance.append(make_provenance(
            field="full_name", source=source, method="github_user_api",
            confidence=SOURCE_CONFIDENCE, raw_value=name_raw,
        ))
    elif login:
        # GitHub login is a fallback display name, lower confidence.
        full_name = login
        provenance.append(make_provenance(
            field="full_name", source=source, method="github_login_fallback",
            confidence=0.4, raw_value=login,
            note="name missing on GitHub profile; used login as fallback",
        ))

    # Bio → headline
    bio = raw.get("bio")
    headline = normalize_name(bio) if bio else None
    if headline:
        provenance.append(make_provenance(
            field="headline", source=source, method="github_user_api",
            confidence=SOURCE_CONFIDENCE, raw_value=bio,
        ))

    # Company → experience
    company_raw = raw.get("company")
    experience: list[Experience] = []
    if company_raw:
        # GitHub often wraps companies in "@org" — strip the @.
        clean_company = company_raw.lstrip("@").strip()
        experience.append(Experience(
            company=normalize_name(clean_company) or None,
            title=headline,
            start=None, end="present",
            summary=None,
        ))
        provenance.append(make_provenance(
            field="experience", source=source, method="github_user_api",
            confidence=SOURCE_CONFIDENCE, raw_value=company_raw,
        ))

    # Location (GitHub returns a free-text string)
    location_raw = raw.get("location")
    location: Location | None = None
    if location_raw:
        parts = [p.strip() for p in location_raw.split(",") if p.strip()]
        country = normalize_country(parts[-1]) if parts else None
        city = parts[0] if parts else None
        region = parts[1] if len(parts) > 1 else None
        location = Location(city=city, region=region, country=country)
        provenance.append(make_provenance(
            field="location", source=source, method="github_user_api",
            confidence=SOURCE_CONFIDENCE, raw_value=location_raw,
            note=None if country else "country not recognized",
        ))

    # Languages → skills (GitHub languages are real signals)
    languages = raw.get("languages") or []
    skills: list[Skill] = canonicalize_skills(languages, source=source)
    if skills:
        provenance.append(make_provenance(
            field="skills", source=source, method="github_repo_languages",
            confidence=0.85,  # high — derived from actual repo languages
            raw_value=languages,
        ))

    # Links
    links = Links()
    html_url = raw.get("html_url")
    if html_url:
        links.github = html_url
        provenance.append(make_provenance(
            field="links.github", source=source, method="github_user_api",
            confidence=SOURCE_CONFIDENCE, raw_value=html_url,
        ))
    blog = raw.get("blog")
    if blog:
        # Normalize blog URL — add scheme if missing.
        if not blog.startswith(("http://", "https://")):
            blog = "https://" + blog
        links.portfolio = blog
        provenance.append(make_provenance(
            field="links.portfolio", source=source, method="github_user_api",
            confidence=0.6, raw_value=blog,
            note="blog from GitHub profile; treated as portfolio",
        ))

    return SourceRecord(
        source=source,
        source_id=sid,
        candidate_id_hint=None,  # GitHub gives no email
        full_name=full_name,
        emails=[],
        phones=[],
        location=location,
        links=links,
        headline=headline,
        years_experience=None,
        skills=skills,
        experience=experience,
        education=[],
        provenance=provenance,
        confidence=SOURCE_CONFIDENCE,
    )
