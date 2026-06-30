"""Silver normalizer for the Resume source (PDF/DOCX/TXT).

The resume is a blob of free text. We extract:
* emails (regex) → emails
* phones (regex + E.164) → phones
* linkedin / github / portfolio URLs → links
* skill keywords (we look up the resume text against the canonical
  skill alias map — this is more reliable than NER for an assignment)
* experience (date-range anchored lines)
* education (regex for University/Degree patterns)
* years of experience (heuristic regex)
"""

from __future__ import annotations

import logging
import re

from ..bronze import BronzeRecord
from . import (
    SourceRecord, Skill, Location, Links, Experience, Education,
    normalize_name,
    extract_emails_from_text, extract_phones_from_text,
    extract_links_from_text, canonicalize_skills,
    extract_experience_from_text, extract_education_from_text,
    infer_years_experience,
    make_provenance, _SKILL_ALIASES,
)

log = logging.getLogger(__name__)

SOURCE_CONFIDENCE = 0.75  # Resume is self-reported but structured


def _extract_skills_from_text(text: str) -> list[str]:
    """Scan ``text`` for any alias in the canonical skill map.

    We check both the alias (e.g. ``"python"``) and the canonical name
    (e.g. ``"Python"``) as whole words. This is more precise than NER
    for an assignment and gives us a deterministic, explainable match.
    """
    if not text:
        return []
    text_low = text.lower()
    found: list[str] = []
    seen: set[str] = set()
    for alias, canon in _SKILL_ALIASES.items():
        # Use word boundaries so "c" doesn't match inside "cache".
        # Special-case single-char aliases (C, R, Go) to require
        # surrounding whitespace/punctuation.
        if len(alias) <= 2:
            pattern = r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])"
        else:
            pattern = r"\b" + re.escape(alias) + r"\b"
        if re.search(pattern, text_low):
            if canon not in seen:
                seen.add(canon)
                found.append(alias)  # preserve original alias for confidence scoring
    return found


def _infer_name_from_resume(text: str) -> str | None:
    """Best-effort: extract the candidate's name from a resume.

    Strategy:
    1. Look for a name in the first 15 non-empty lines of the resume.
    2. Merge consecutive short all-caps lines (e.g. "YOUR" + "NAME").
    3. Skip lines that look like job titles, contact info, section
       headers, or lorem ipsum placeholder text.
    4. Return None if no plausible name is found — better honestly
       empty than wrong.
    """
    if not text:
        return None
    skip_prefixes = (
        "contact", "phone", "email", "address", "education", "experience",
        "skills", "work", "summary", "about", "projects", "certifications",
        "achievements", "references", "hobbies", "languages", "objective",
        "profile", "your", "name:", "curriculum", "resume", "cv",
        "school", "work name", "company", "position",
    )
    title_keywords = (
        "engineer", "developer", "designer", "manager", "consultant",
        "architect", "analyst", "scientist", "specialist", "administrator",
        "director", "lead", "intern",
    )
    # Lorem ipsum is the universal placeholder text in resume templates.
    # Note: we don't block "john doe" / "jane doe" because those are
    # commonly used in real test/sample resumes (e.g. OpenResume).
    placeholder_markers = ("lorem ipsum", "dummy text", "place your", "your name",
                            "name surname", "first last",
                            "sample text", "type here", "enter name")
    lines = text.splitlines()
    # Only look at the first 10 non-empty lines — the name is always
    # at the very top of a resume (within the first few lines).
    candidate_lines: list[str] = []
    for line in lines:
        ln = line.strip()
        if not ln:
            continue
        candidate_lines.append(ln)
        if len(candidate_lines) >= 10:
            break

    # Try to merge consecutive short all-caps lines (e.g. "YOUR" + "NAME").
    merged: list[str] = []
    i = 0
    while i < len(candidate_lines):
        ln = candidate_lines[i]
        # If this line is all-caps, short, and the next line is also
        # all-caps short, merge them.
        if (
            len(ln) <= 20
            and ln.upper() == ln
            and any(c.isalpha() for c in ln)
            and i + 1 < len(candidate_lines)
            and len(candidate_lines[i + 1]) <= 20
            and candidate_lines[i + 1].upper() == candidate_lines[i + 1]
            and any(c.isalpha() for c in candidate_lines[i + 1])
        ):
            merged.append(ln + " " + candidate_lines[i + 1])
            i += 2
            continue
        merged.append(ln)
        i += 1

    for ln in merged:
        low = ln.lower()
        # Skip lines that look like contact info or contain digits.
        if "@" in ln or "http" in low or any(c.isdigit() for c in ln):
            continue
        # Skip lines that start with a known section header.
        if any(low.startswith(p) for p in skip_prefixes):
            continue
        # Skip lines that are too long (probably a sentence).
        if len(ln) > 60:
            continue
        # Skip all-caps short lines (handled by merge, but just in case).
        if ln.upper() == ln and len(ln.split()) <= 3:
            continue
        # Skip lines that look like job titles (headlines).
        if any(kw in low for kw in title_keywords):
            continue
        # Skip lines with slashes (e.g. "Web/ UX Designer").
        if "/" in ln:
            continue
        # Skip placeholder/lorem ipsum text.
        if any(marker in low for marker in placeholder_markers):
            continue
        # Name should be 1-5 words, mostly alphabetic.
        words = ln.split()
        if not (1 <= len(words) <= 5):
            continue
        alpha_ratio = sum(c.isalpha() or c.isspace() or c in "-'" for c in ln) / len(ln)
        if alpha_ratio < 0.8:
            continue
        # Skip if it looks like a sentence (has a colon followed by lowercase).
        if ": " in ln and ln.split(": ", 1)[1][:1].islower():
            continue
        return ln
    return None


def normalize_resume_record(bronze: BronzeRecord) -> SourceRecord:
    raw = bronze.raw
    source = bronze.source
    sid = bronze.source_id
    text: str = raw.get("text", "") or ""

    # Clean up soft hyphens (\xad) and other Unicode hyphen variants that
    # pdfplumber sometimes emits inside words (e.g. "open­source") and
    # as date separators (e.g. "Sep. 2023 ­ Mar. 2024"). We replace
    # intra-word soft hyphens with nothing (join the word) and keep
    # regular hyphens for date ranges.
    text = text.replace("\xad", "")
    text = text.replace("\u2010", "-").replace("\u2011", "-")
    # Also normalize the replacement character and other artifacts.
    text = text.replace("\ufffd", "")
    # Replace null bytes (sometimes appear in PDF text extraction).
    text = text.replace("\x00", "")

    provenance: list = []

    # --- Name -----------------------------------------------------------
    full_name = _infer_name_from_resume(text)
    if full_name:
        provenance.append(make_provenance(
            field="full_name", source=source, method="first_line_heuristic",
            confidence=0.6, raw_value=full_name,
            note="inferred from first non-empty non-contact line",
        ))

    # --- Emails ---------------------------------------------------------
    emails = extract_emails_from_text(text)
    if emails:
        provenance.append(make_provenance(
            field="emails", source=source, method="regex_email",
            confidence=0.95, raw_value=emails,
        ))

    # --- Phones ---------------------------------------------------------
    phones = extract_phones_from_text(text)
    if phones:
        provenance.append(make_provenance(
            field="phones", source=source, method="regex_phone+E164",
            confidence=0.85, raw_value=phones,
        ))

    # --- Links ----------------------------------------------------------
    link_dict = extract_links_from_text(text)
    links = Links(
        linkedin=link_dict.get("linkedin"),
        github=link_dict.get("github"),
        portfolio=link_dict.get("portfolio"),
        other=link_dict.get("other", []),
    )
    for fname, val in [("links.linkedin", links.linkedin), ("links.github", links.github), ("links.portfolio", links.portfolio)]:
        if val:
            provenance.append(make_provenance(
                field=fname, source=source, method="regex_url",
                confidence=0.9, raw_value=val,
            ))

    # --- Skills ---------------------------------------------------------
    raw_skills = _extract_skills_from_text(text)
    skills: list[Skill] = canonicalize_skills(raw_skills, source=source)
    if skills:
        provenance.append(make_provenance(
            field="skills", source=source, method="alias_map_scan",
            confidence=0.8, raw_value=raw_skills,
            note=f"{len(skills)} canonical skills detected",
        ))

    # --- Experience -----------------------------------------------------
    experience: list[Experience] = extract_experience_from_text(text, source)
    if experience:
        provenance.append(make_provenance(
            field="experience", source=source, method="date_range_regex",
            confidence=0.6, raw_value=None,
            note=f"{len(experience)} experience rows parsed",
        ))

    # --- Education ------------------------------------------------------
    education: list[Education] = extract_education_from_text(text)
    if education:
        provenance.append(make_provenance(
            field="education", source=source, method="edu_regex",
            confidence=0.6, raw_value=None,
            note=f"{len(education)} education rows parsed",
        ))

    # --- Years of experience -------------------------------------------
    yoe = infer_years_experience(text)
    if yoe is not None:
        provenance.append(make_provenance(
            field="years_experience", source=source, method="yoe_regex",
            confidence=0.5, raw_value=yoe,
            note="heuristic — derived from free text",
        ))

    return SourceRecord(
        source=source,
        source_id=sid,
        candidate_id_hint=emails[0] if emails else None,
        full_name=full_name,
        emails=emails,
        phones=phones,
        location=None,  # resume location parsing is intentionally omitted
        links=links,
        headline=None,  # resume headlines are too varied to extract reliably
        years_experience=yoe,
        skills=skills,
        experience=experience,
        education=education,
        provenance=provenance,
        confidence=SOURCE_CONFIDENCE,
    )
