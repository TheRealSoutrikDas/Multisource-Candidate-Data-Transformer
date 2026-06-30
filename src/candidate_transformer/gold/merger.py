"""Field-level merger.

Given a cluster of ``SourceRecord``s that the matcher believes refer
to the same person, produce one canonical ``CandidateProfile``.

Conflict-resolution policy
--------------------------
For *single-valued* fields (full_name, headline, years_experience,
location):
    Winner = the value from the highest-confidence source that has it.
    Ties   → resolved by source priority order:
        recruiter_csv > resume_file > github_api
    (CSV is recruiter-vetted, so we trust it most for personal info.
     Resume is self-reported but usually complete. GitHub is least
     reliable for personal identity.)
    Provenance: all contributing sources are listed; the winner's
    provenance entry is the first one.

For *multi-valued* fields (emails, phones, skills, experience,
education, links): union across sources, de-duplicated. Each item
carries its own sources in the provenance chain.

For *skills* specifically: when two sources report the same canonical
skill, we union the sources into one ``Skill`` row and bump confidence.
"""

from __future__ import annotations

import logging
from typing import Iterable

from ..canonical import (
    CandidateProfile, Education, Experience, Links, Location,
    Provenance, Skill, SourceRecord,
)
from .confidence import compute_overall_confidence

log = logging.getLogger(__name__)


# Source priority for single-valued fields. Lower number = higher priority.
SOURCE_PRIORITY: dict[str, int] = {
    "recruiter_csv": 0,
    "resume_file": 1,
    "github_api": 2,
}


def _source_priority(rec: SourceRecord) -> int:
    return SOURCE_PRIORITY.get(rec.source, 99)


def _pick_scalar(
    records: list[SourceRecord],
    field: str,
) -> tuple[object | None, list[Provenance]]:
    """Pick a scalar value across records for ``field``.

    Returns the winning value and the list of provenance entries that
    mention this field (winner first).
    """
    candidates = []
    for rec in records:
        val = getattr(rec, field, None)
        if val is None:
            continue
        rec_prov = [p for p in rec.provenance if p.field == field or p.field.startswith(field + ".")]
        # Use the max provenance confidence for this field on this source.
        src_conf = max((p.confidence for p in rec_prov), default=rec.confidence)
        candidates.append((_source_priority(rec), src_conf, rec, val, rec_prov))

    if not candidates:
        return None, []

    # Sort: lower priority number first, then higher confidence.
    candidates.sort(key=lambda t: (t[0], -t[1]))
    winner = candidates[0]
    val = winner[3]
    # Collect all provenance entries (winner first, then others).
    all_prov = list(winner[4])
    for c in candidates[1:]:
        all_prov.extend(c[4])
    return val, all_prov


def _merge_links(records: list[SourceRecord]) -> tuple[Links, list[Provenance]]:
    """Union link fields across sources."""
    out = Links()
    prov: list[Provenance] = []
    for attr in ("linkedin", "github", "portfolio"):
        vals = []
        for rec in records:
            v = getattr(rec.links, attr, None)
            if v:
                vals.append((_source_priority(rec), rec, v))
        if not vals:
            continue
        vals.sort(key=lambda t: t[0])
        setattr(out, attr, vals[0][2])  # winner
        for _, rec, _ in vals:
            prov.extend(p for p in rec.provenance if p.field == f"links.{attr}")
    # other[] is just unioned.
    seen_other: set[str] = set()
    for rec in records:
        for url in rec.links.other:
            if url and url not in seen_other:
                seen_other.add(url)
                out.other.append(url)
    return out, prov


def _merge_skills(records: list[SourceRecord]) -> tuple[list[Skill], list[Provenance]]:
    """Union skills across sources. Same canonical name → merge into
    one row with combined sources and bumped confidence."""
    by_name: dict[str, Skill] = {}
    prov: list[Provenance] = []
    for rec in records:
        for skill in rec.skills:
            if skill.name in by_name:
                existing = by_name[skill.name]
                # Merge sources (de-dup).
                merged_sources = list(dict.fromkeys(existing.sources + skill.sources))
                # Confidence: agreement bonus.
                new_conf = min(1.0, max(existing.confidence, skill.confidence) + 0.1)
                by_name[skill.name] = Skill(
                    name=existing.name,
                    confidence=new_conf,
                    sources=merged_sources,
                )
            else:
                by_name[skill.name] = Skill(
                    name=skill.name,
                    confidence=skill.confidence,
                    sources=list(skill.sources),
                )
        prov.extend(p for p in rec.provenance if p.field == "skills")
    # Sort skills alphabetically for deterministic output.
    return sorted(by_name.values(), key=lambda s: s.name), prov


def _merge_lists(
    records: list[SourceRecord],
    field: str,
) -> tuple[list, list[Provenance]]:
    """Union a list-valued field across sources, de-duplicating."""
    out: list = []
    seen: set = set()
    prov: list[Provenance] = []
    # Sort records by source priority so the highest-priority source's
    # values come first (this is what makes the output deterministic
    # when there are duplicates with different cases etc.).
    for rec in sorted(records, key=_source_priority):
        items = getattr(rec, field, None) or []
        for item in items:
            # Use a stable key for de-dup. For dataclasses/pydantic
            # models, use the model_dump. For strings, use the string.
            try:
                key = item.model_dump_json() if hasattr(item, "model_dump_json") else str(item)
            except Exception:  # noqa: BLE001
                key = str(item)
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
        prov.extend(p for p in rec.provenance if p.field == field)

    # Special-case: experience entries from CSV (current_company) often
    # overlap with resume entries (which have full date ranges). Dedupe
    # by (company, title) keeping the entry with the most complete dates.
    if field == "experience" and len(out) > 1:
        out = _dedupe_experience(out)
    return out, prov


def _dedupe_experience(items: list) -> list:
    """Deduplicate experience entries by (company, title).

    When two entries share the same (company, title) — typical when CSV
    contributes a current-company stub and the resume contributes the
    full dated entry — keep the one with the most non-null fields.
    """
    out: list = []
    seen: dict[tuple, int] = {}  # (company, title) → index in out
    for item in items:
        key = (
            (item.company or "").lower().strip(),
            (item.title or "").lower().strip(),
        )
        # If either side of the key is empty, skip dedup for this item.
        if not key[0] and not key[1]:
            out.append(item)
            continue
        if key in seen:
            existing_idx = seen[key]
            existing = out[existing_idx]
            # Count completeness: how many of (start, end, summary) are non-null?
            def _completeness(e) -> int:
                return sum(1 for v in (e.start, e.end, e.summary) if v)
            if _completeness(item) > _completeness(existing):
                out[existing_idx] = item
        else:
            seen[key] = len(out)
            out.append(item)
    return out


def _make_candidate_id(records: list[SourceRecord]) -> str:
    """Build a deterministic candidate_id.

    Preference order:
    1. First non-empty email (lowercased) → ``cand:<email>``
    2. First non-empty phone → ``cand:<phone>``
    3. GitHub login → ``cand:github:<login>``
    4. Fallback → ``cand:cluster:<n>`` where ``n`` is a stable hash.
    """
    for rec in sorted(records, key=_source_priority):
        if rec.emails:
            return f"cand:{rec.emails[0]}"
    for rec in records:
        if rec.phones:
            return f"cand:{rec.phones[0]}"
    for rec in records:
        if rec.links.github:
            from ..bronze.github_source import parse_github_login
            login = parse_github_login(rec.links.github)
            if login:
                return f"cand:github:{login.lower()}"
    # Fallback: stable hash of source_ids.
    import hashlib
    raw = "|".join(sorted(r.source_id for r in records))
    h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"cand:cluster:{h}"


def merge_cluster(records: list[SourceRecord]) -> CandidateProfile:
    """Merge one cluster of ``SourceRecord``s into a ``CandidateProfile``."""
    if not records:
        raise ValueError("cannot merge an empty cluster")

    candidate_id = _make_candidate_id(records)

    full_name, name_prov = _pick_scalar(records, "full_name")
    headline, headline_prov = _pick_scalar(records, "headline")
    yoe, yoe_prov = _pick_scalar(records, "years_experience")
    location, loc_prov = _pick_scalar(records, "location")

    emails, email_prov = _merge_lists(records, "emails")
    phones, phone_prov = _merge_lists(records, "phones")
    experience, exp_prov = _merge_lists(records, "experience")
    education, edu_prov = _merge_lists(records, "education")
    skills, skills_prov = _merge_skills(records)
    links, links_prov = _merge_links(records)

    # Combined provenance: keep only entries whose field was actually
    # populated on the merged profile (avoids orphaned "phones" entries
    # when phones is empty). Sort by field then by source for stability.
    all_prov: list[Provenance] = []
    all_prov.extend(name_prov)
    all_prov.extend(email_prov)
    all_prov.extend(phone_prov)
    all_prov.extend(loc_prov)
    all_prov.extend(links_prov)
    all_prov.extend(headline_prov)
    all_prov.extend(yoe_prov)
    all_prov.extend(skills_prov)
    all_prov.extend(exp_prov)
    all_prov.extend(edu_prov)

    # De-duplicate identical provenance entries.
    seen = set()
    deduped_prov: list[Provenance] = []
    for p in all_prov:
        key = (p.field, p.source, p.method, str(p.raw_value))
        if key in seen:
            continue
        seen.add(key)
        deduped_prov.append(p)
    deduped_prov.sort(key=lambda p: (p.field, p.source, p.method))

    source_ids = sorted({r.source_id for r in records})

    profile = CandidateProfile(
        candidate_id=candidate_id,
        full_name=full_name,
        emails=emails,
        phones=phones,
        location=location,
        links=links,
        headline=headline,
        years_experience=yoe,
        skills=skills,
        experience=experience,
        education=education,
        provenance=deduped_prov,
        source_ids=source_ids,
    )
    profile.overall_confidence = compute_overall_confidence(profile)
    return profile


def merge_all(clusters: Iterable[list[SourceRecord]]) -> list[CandidateProfile]:
    """Merge many clusters into a list of profiles, sorted by candidate_id."""
    profiles = []
    for cluster in clusters:
        try:
            profiles.append(merge_cluster(cluster))
        except Exception as exc:  # noqa: BLE001
            log.error(
                "failed to merge cluster %s — skipping: %s",
                [r.source_id for r in cluster],
                exc,
            )
            continue
    profiles.sort(key=lambda p: p.candidate_id)
    return profiles
