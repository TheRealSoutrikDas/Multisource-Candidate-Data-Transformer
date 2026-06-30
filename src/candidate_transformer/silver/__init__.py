"""Silver layer: per-source normalization.

Bronze gives us raw payloads. Silver turns each raw payload into a
``SourceRecord`` whose fields line up with the canonical schema, with
all values normalized:

* phones   → E.164 (e.g. ``+14155551234``)
* dates    → ``YYYY-MM`` (e.g. ``2021-03``)
* country  → ISO-3166 alpha-2 (e.g. ``US``, ``IN``)
* skills   → canonical names from a small curated alias map
* emails   → lower-cased, trimmed

If a value cannot be normalized, it becomes ``None`` and a provenance
entry is added noting the failure (so downstream never silently loses
the signal).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

import phonenumbers

from ..canonical import (
    Education,
    Experience,
    Links,
    Location,
    Provenance,
    Skill,
    SourceRecord,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Phones — E.164
# ---------------------------------------------------------------------------


def normalize_phone(raw: str, default_region: str | None = None) -> Optional[str]:
    """Parse ``raw`` into an E.164 string.

    ``default_region`` is an ISO-3166 alpha-2 code used to disambiguate
    local numbers (e.g. "415 555 1234" → US). If parsing fails, returns
    ``None``.

    Note: we use ``is_possible_number`` (lenient) rather than
    ``is_valid_number`` (strict) because many real resumes contain
    numbers that are structurally valid but use fictional area codes
    (e.g. ``+1-123-456-7890`` in sample resumes). ``is_possible_number``
    accepts these; ``is_valid_number`` would reject them.
    """
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        num = phonenumbers.parse(raw, default_region)
        if not phonenumbers.is_possible_number(num):
            return None
        return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        return None
    except Exception as exc:  # noqa: BLE001
        log.debug("phone normalization failed for %r: %s", raw, exc)
        return None


# ---------------------------------------------------------------------------
# Dates — YYYY-MM (and YYYY for end-years of education)
# ---------------------------------------------------------------------------


_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


# A small battery of patterns. We try each in order until one matches.
_DATE_PATTERNS = [
    # 2021-03 / 2021-3
    (re.compile(r"^(?P<y>\d{4})[-/](?P<m>\d{1,2})$"), "ymd_dash"),
    # 03/2021 / 3/2021
    (re.compile(r"^(?P<m>\d{1,2})[-/](?P<y>\d{4})$"), "mdy_dash"),
    # March 2021 / Mar 2021 / Mar. 2021
    # Also handles "Feb2026" (no space between month and year — common
    # in resumes extracted from PDFs with tight kerning).
    (re.compile(r"^(?P<m>[A-Za-z]{3,9})\.?\s*(?P<y>\d{4})$"), "month_name"),
    # 2021 March / 2021 Mar
    (re.compile(r"^(?P<y>\d{4})\s*(?P<m>[A-Za-z]{3,9})\.?$"), "year_month_name"),
    # 2021 (year only)
    (re.compile(r"^(?P<y>\d{4})$"), "year_only"),
]


def normalize_date(raw: str | None) -> Optional[str]:
    """Normalize a date string to ``YYYY-MM``. Returns ``None`` on failure."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    low = raw.lower()
    if low in {"present", "current", "now", "ongoing", "till date", "till now"}:
        return "present"

    for pat, kind in _DATE_PATTERNS:
        m = pat.match(low)
        if not m:
            continue
        try:
            y = int(m.group("y"))
            # Conservatively accept 1950–2099 — anything outside this
            # range is almost certainly a misparse (e.g. a 4-digit ID
            # mistaken for a year).
            if y < 1950 or y > 2099:
                return None
            if kind == "year_only":
                return f"{y:04d}"
            month_str = m.group("m")
            if month_str.isdigit():
                month = int(month_str)
            else:
                month = _MONTHS.get(month_str.rstrip("."))
            if month is None or not 1 <= month <= 12:
                return None
            return f"{y:04d}-{month:02d}"
        except (ValueError, KeyError):
            return None
    return None


def normalize_year(raw: str | int | None) -> Optional[int]:
    """Normalize a year string/int to a 4-digit int (or None)."""
    if raw is None:
        return None
    if isinstance(raw, int):
        y = raw
    else:
        try:
            y = int(str(raw).strip())
        except ValueError:
            return None
    if 1900 <= y <= 2100:
        return y
    return None


# ---------------------------------------------------------------------------
# Country — ISO-3166 alpha-2
# ---------------------------------------------------------------------------

# A pragmatic lookup. Not exhaustive — covers common inputs in resumes.
_COUNTRY_ALIASES: dict[str, str] = {
    "us": "US", "usa": "US", "u.s.a": "US", "u.s.a.": "US", "united states": "US",
    "united states of america": "US", "america": "US",
    "in": "IN", "india": "IN", "bharat": "IN",
    "uk": "GB", "u.k": "GB", "u.k.": "GB", "united kingdom": "GB",
    "great britain": "GB", "britain": "GB", "england": "GB",
    "ca": "CA", "canada": "CA",
    "au": "AU", "australia": "AU",
    "de": "DE", "germany": "DE", "deutschland": "DE",
    "fr": "FR", "france": "FR",
    "sg": "SG", "singapore": "SG",
    "ae": "AE", "uae": "AE", "united arab emirates": "AE",
    "ie": "IE", "ireland": "IE",
    "nl": "NL", "netherlands": "NL", "the netherlands": "NL",
    "es": "ES", "spain": "ES",
    "it": "IT", "italy": "IT",
    "br": "BR", "brazil": "BR",
    "mx": "MX", "mexico": "MX",
    "jp": "JP", "japan": "JP",
    "cn": "CN", "china": "CN",
    "ch": "CH", "switzerland": "CH",
    "se": "SE", "sweden": "SE",
    "no": "NO", "norway": "NO",
    "nz": "NZ", "new zealand": "NZ",
    "za": "ZA", "south africa": "ZA",
    "ru": "RU", "russia": "RU",
    "pl": "PL", "poland": "PL",
    "pt": "PT", "portugal": "PT",
    "il": "IL", "israel": "IL",
}


def normalize_country(raw: str | None) -> Optional[str]:
    """Normalize a country name/code to ISO-3166 alpha-2."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    low = raw.lower()
    if low in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[low]
    # 2-letter codes pass through (uppercased) if they look plausible.
    if len(low) == 2 and low.isalpha():
        return low.upper()
    return None


# ---------------------------------------------------------------------------
# Emails
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def normalize_email(raw: str | None) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip().lower()
    if not raw:
        return None
    if _EMAIL_RE.match(raw):
        return raw
    return None


def extract_emails_from_text(text: str) -> list[str]:
    """Find all valid-looking emails in a chunk of free text."""
    if not text:
        return []
    seen: list[str] = []
    for match in re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", text):
        norm = normalize_email(match)
        if norm and norm not in seen:
            seen.append(norm)
    return seen


def extract_phones_from_text(text: str, default_region: str | None = None) -> list[str]:
    """Find phone-like substrings in free text and normalize them."""
    if not text:
        return []
    # Clean up soft hyphens and other Unicode hyphen variants that
    # pdfplumber sometimes emits (\xad, ‐, ‑, etc.).
    cleaned = text.replace("\xad", "").replace("\u2010", "-").replace("\u2011", "-")
    seen: list[str] = []
    # A loose pattern — capture anything that looks like a phone.
    candidates = re.findall(
        r"(?:\+?\d[\d\s\-\(\)\.]{7,}\d)",
        cleaned,
    )
    for cand in candidates:
        norm = normalize_phone(cand, default_region=default_region)
        if norm and norm not in seen:
            seen.append(norm)
    return seen


# ---------------------------------------------------------------------------
# Skills — canonical names
# ---------------------------------------------------------------------------

# A small curated alias map. In a production system this would live in
# an external taxonomy file and be editable without code changes.
_SKILL_ALIASES: dict[str, str] = {
    # Languages
    "python": "Python", "python3": "Python", "py": "Python",
    "javascript": "JavaScript", "js": "JavaScript", "es6": "JavaScript",
    "typescript": "TypeScript", "ts": "TypeScript",
    "java": "Java",
    "c": "C", "c++": "C++", "cpp": "C++",
    "c#": "C#", "csharp": "C#", "c sharp": "C#",
    "go": "Go", "golang": "Go",
    "rust": "Rust", "rs": "Rust",
    "ruby": "Ruby",
    "php": "PHP",
    "swift": "Swift",
    "kotlin": "Kotlin",
    "scala": "Scala",
    "r": "R",
    "matlab": "MATLAB",
    "perl": "Perl",
    "bash": "Bash", "shell": "Bash", "shell scripting": "Bash",
    "sql": "SQL",
    "html": "HTML", "html5": "HTML",
    "css": "CSS", "css3": "CSS",
    # Web frameworks
    "react": "React", "react.js": "React", "reactjs": "React",
    "react native": "React Native",
    "angular": "Angular", "angularjs": "Angular",
    "vue": "Vue", "vue.js": "Vue", "vuejs": "Vue",
    "next.js": "Next.js", "nextjs": "Next.js",
    "django": "Django",
    "flask": "Flask",
    "fastapi": "FastAPI",
    "node.js": "Node.js", "nodejs": "Node.js", "node": "Node.js",
    "express": "Express", "express.js": "Express",
    "spring": "Spring", "spring boot": "Spring Boot",
    "rails": "Rails", "ruby on rails": "Rails",
    # Cloud / DevOps
    "aws": "Amazon Web Services", "amazon web services": "Amazon Web Services",
    "amazon web services (aws)": "Amazon Web Services",
    "gcp": "Google Cloud Platform", "google cloud": "Google Cloud Platform",
    "google cloud platform": "Google Cloud Platform",
    "azure": "Microsoft Azure", "microsoft azure": "Microsoft Azure",
    "docker": "Docker",
    "kubernetes": "Kubernetes", "k8s": "Kubernetes",
    "terraform": "Terraform",
    "ansible": "Ansible",
    "jenkins": "Jenkins",
    "ci/cd": "CI/CD", "cicd": "CI/CD",
    "git": "Git",
    "github": "GitHub",
    "gitlab": "GitLab",
    # Data
    "mysql": "MySQL",
    "postgresql": "PostgreSQL", "postgres": "PostgreSQL",
    "mongodb": "MongoDB", "mongo": "MongoDB",
    "redis": "Redis",
    "elasticsearch": "Elasticsearch",
    "kafka": "Apache Kafka",
    "spark": "Apache Spark",
    "hadoop": "Apache Hadoop",
    "airflow": "Apache Airflow",
    "tableau": "Tableau",
    "power bi": "Power BI", "powerbi": "Power BI",
    # ML
    "machine learning": "Machine Learning", "ml": "Machine Learning",
    "deep learning": "Deep Learning",
    "nlp": "Natural Language Processing",
    "natural language processing": "Natural Language Processing",
    "computer vision": "Computer Vision",
    "tensorflow": "TensorFlow",
    "pytorch": "PyTorch",
    "scikit-learn": "scikit-learn", "sklearn": "scikit-learn",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "scipy": "SciPy",
    # Practices
    "agile": "Agile",
    "scrum": "Scrum",
    "tdd": "Test-Driven Development",
    "rest": "REST", "rest api": "REST",
    "graphql": "GraphQL",
    "microservices": "Microservices",
    "linux": "Linux",
    "unix": "Unix",
    # Design tools
    "photoshop": "Adobe Photoshop",
    "illustrator": "Adobe Illustrator",
    "dreamweaver": "Adobe Dreamweaver", "dreamviwer": "Adobe Dreamweaver",
    "figma": "Figma",
    "sketch": "Sketch",
    "indesign": "Adobe InDesign",
    "premiere": "Adobe Premiere Pro",
    "after effects": "Adobe After Effects",
    "xd": "Adobe XD",
    "canva": "Canva",
    # Other common skills
    "java script": "JavaScript", "javascript": "JavaScript",
    "java scrpt": "JavaScript", "java-script": "JavaScript",
    "ts": "TypeScript",
    "ux": "User Experience (UX)",
    "ui": "User Interface (UI)",
    "user experience": "User Experience (UX)",
    "user interface": "User Interface (UI)",
    "seo": "Search Engine Optimization (SEO)",
    "sem": "Search Engine Marketing (SEM)",
    "wordpress": "WordPress",
    "shopify": "Shopify",
    "jira": "Jira",
    "confluence": "Confluence",
    "slack": "Slack",
    "notion": "Notion",
    "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "word": "Microsoft Word",
    "outlook": "Microsoft Outlook",
    "sap": "SAP",
    "salesforce": "Salesforce",
}


def canonicalize_skill(raw: str | None) -> Optional[str]:
    """Map a free-form skill name to its canonical form. Returns
    ``None`` if the input is empty. Unknown skills pass through
    Title-Cased (we don't drop them — Silver keeps them with lower
    confidence)."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    low = raw.lower()
    if low in _SKILL_ALIASES:
        return _SKILL_ALIASES[low]
    # Title-case fallback — preserves the skill but marks it uncanonical.
    return raw.title()


def canonicalize_skills(
    raw_skills: list[str],
    source: str,
) -> list[Skill]:
    """Convert a list of raw skill strings into canonical ``Skill``
    objects. Each skill is one ``Skill`` row; the same canonical name
    is never emitted twice."""
    out: list[Skill] = []
    seen: set[str] = set()
    for raw in raw_skills:
        canon = canonicalize_skill(raw)
        if not canon:
            continue
        if canon in seen:
            continue
        seen.add(canon)
        # Confidence: 1.0 if the alias was known, 0.6 if it was a
        # Title-Cased fallback (unknown to our taxonomy).
        confidence = 1.0 if raw.lower() in _SKILL_ALIASES else 0.6
        out.append(Skill(name=canon, confidence=confidence, sources=[source]))
    return out


# ---------------------------------------------------------------------------
# Names — light cleanup only (no invention)
# ---------------------------------------------------------------------------


def normalize_name(raw: str | None) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = re.sub(r"\s+", " ", raw).strip()
    return cleaned or None


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

_LINKEDIN_RE = re.compile(
    r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_\-%]+/?",
    re.IGNORECASE,
)
_GITHUB_RE = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9](?:[A-Za-z0-9\-]{0,38}[A-Za-z0-9])?/?",
    re.IGNORECASE,
)
# Also detect portfolio / personal sites referenced as "Portfolio:",
# "Website:", "Blog:", "Site:" labels — common in resumes.
_PORTFOLIO_LABEL_RE = re.compile(
    r"(?:portfolio|website|blog|site|homepage)\s*[:\-]\s*(\S+)",
    re.IGNORECASE,
)


def extract_links_from_text(text: str) -> dict[str, Optional[str]]:
    """Find LinkedIn / GitHub / portfolio links in free text.

    Handles:
    * Full URLs: ``https://www.linkedin.com/in/foo``
    * Scheme-less: ``linkedin.com/in/foo`` (common in resumes)
    * Pipe-separated lists: ``linkedin.com/in/foo|github.com/bar``
    """
    out: dict[str, Optional[str]] = {"linkedin": None, "github": None, "portfolio": None, "other": []}
    if not text:
        return out

    li = _LINKEDIN_RE.search(text)
    if li:
        url = li.group(0).rstrip("|")
        # Add https:// if scheme is missing.
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        out["linkedin"] = url.rstrip("/")

    # For GitHub, we need to be careful not to match the linkedin URL
    # or the api.github.com URL. Search the whole text but skip if it's
    # part of an already-matched linkedin URL.
    gh_match = None
    for m in _GITHUB_RE.finditer(text):
        url = m.group(0).rstrip("|")
        # Skip if this is part of the linkedin URL we already matched.
        if out["linkedin"] and url in out["linkedin"]:
            continue
        # Skip "github.com/organizations" / "github.com/orgs" / etc.
        login = url.split("github.com/", 1)[-1].strip("/") if "github.com/" in url else ""
        if not login or login.lower() in {"orgs", "organizations", "search", "explore",
                                            "about", "pricing", "features", "security",
                                            "team", "enterprise", "topics", "trending",
                                            "collections", "events", "sponsors"}:
            continue
        gh_match = url
        break
    if gh_match:
        if not gh_match.startswith(("http://", "https://")):
            gh_match = "https://" + gh_match
        out["github"] = gh_match.rstrip("/")

    # Portfolio / personal site from explicit label.
    pm = _PORTFOLIO_LABEL_RE.search(text)
    if pm:
        url = pm.group(1).rstrip(",|;")
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        out["portfolio"] = url or None

    return out


# ---------------------------------------------------------------------------
# Years of experience — light heuristic on free text
# ---------------------------------------------------------------------------

_YEARS_EXP_RE = re.compile(
    r"(?P<n>\d{1,2})\s*\+?\s*(?:years?|yrs?)"
    r"(?:\s*(?:of\s*)?(?:experience|exp|professional))?",
    re.IGNORECASE,
)


def infer_years_experience(text: str | None) -> Optional[int]:
    """Best-effort inference of total years of experience from text."""
    if not text:
        return None
    m = _YEARS_EXP_RE.search(text)
    if not m:
        return None
    try:
        n = int(m.group("n"))
    except ValueError:
        return None
    if 0 <= n <= 60:
        return n
    return None


# ---------------------------------------------------------------------------
# Date-range parsing for experience bullets
# ---------------------------------------------------------------------------

_DATE_RANGE_RE = re.compile(
    # Start: a month+year, M/D year, or 4-digit year.
    r"(?P<start>[A-Za-z]{3,9}\.?\s*\d{4}|\d{1,2}[-/]\d{4}|\d{4}[-/]\d{1,2}|\d{4})\s*"
    # Separator: dash, en-dash, em-dash, "to", OR (for soft-hphen-cleaned
    # text like "Sep. 2023  Mar. 2024") two+ spaces followed by a month name,
    # OR "and" (e.g. "Summer 2012 and 2013").
    r"(?:-|–|—|to|\s{2,}(?=[A-Za-z]{3,9}\.?\s*\d{4})|\s+and\s+)\s*"
    r"(?P<end>[A-Za-z]{3,9}\.?\s*\d{4}|\d{1,2}[-/]\d{4}|\d{4}[-/]\d{1,2}|\d{4}|present|current|now)",
    re.IGNORECASE,
)


def extract_experience_from_text(
    text: str | None,
    source: str,
) -> list[Experience]:
    """Lightweight resume experience extraction.

    Handles two common resume formats:
    1. **Title + dates on one line, company on the next:**
       ``Data Engineering Intern Feb 2026 – May 2026``
       ``V4C.ai – Retail Analytics Lakehouse Pune, India``
    2. **Company/title on the line above, dates on current:**
       ``Google — Senior Software Engineer``
       ``March 2021 - Present``

    Strategy: find each date-range line WITHIN the EXPERIENCE section,
    then look at the current line (minus the date range) AND the
    previous AND next lines for company/title signals.
    """
    if not text:
        return []
    out: list[Experience] = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Section headers — we only extract experience from within the
    # EXPERIENCE section (not EDUCATION, PROJECTS, etc.).
    section_headers = {
        "experience", "work experience", "professional experience",
        "employment history", "work history", "projects",
        "education", "skills", "achievements", "certifications",
        "summary", "objective", "about", "contact",
        # Additional section headers seen in real resumes:
        "volunteer experience", "volunteer work", "volunteering",
        "on campus involvement", "campus involvement",
        "leadership experience", "financial leadership experience",
        "early career experience", "relevant experience",
        "work & volunteer experience", "employment",
        "career history", "professional background",
        "honors/awards", "honors & awards", "awards",
        "publications", "research", "teaching experience",
        "military experience", "affiliations",
    }
    # Sections where date ranges should NOT be treated as experience.
    non_experience_sections = {
        "education", "skills", "achievements", "certifications",
        "summary", "objective", "about", "contact",
    }

    title_keywords = ("engineer", "developer", "designer", "manager",
                      "lead", "architect", "scientist", "analyst",
                      "intern", "consultant", "director", "specialist",
                      "administrator", "programmer", "researcher",
                      "head", "officer", "founder", "owner",
                      "associate", "principal", "staff", "senior",
                      "junior", "trainee", "apprentice",
                      # Additional title keywords:
                      "assistant", "teaching", "tutor",
                      "instructor", "lecturer", "professor", "fellow",
                      "coordinator", "supervisor", "advisor",
                      "ambassador", "representative", "volunteer",
                      "captain", "president", "partner", "chairman")

    def _is_section_header(line: str) -> bool:
        return line.lower().strip(" :•") in section_headers

    def _looks_like_title(line: str) -> bool:
        return any(kw in line.lower() for kw in title_keywords)

    # Track which section we're currently in.
    current_section: Optional[str] = None

    for i, line in enumerate(lines):
        # Update current section if this line is a section header.
        if _is_section_header(line):
            current_section = line.lower().strip(" :•")
            continue

        # Skip date ranges in non-experience sections (education year
        # ranges like "2022–2026" should not become experience entries).
        if current_section in non_experience_sections:
            continue

        m = _DATE_RANGE_RE.search(line)
        if not m:
            continue
        start = normalize_date(m.group("start"))
        end = normalize_date(m.group("end"))

        # Skip year-only ranges (e.g. "2022–2026") — these are almost
        # always education or project date ranges, not work experience.
        # Real experience entries have at least a month in the start date.
        if start and len(start) == 4 and end and (len(end) == 4 or end == "present"):
            # But allow "2021 - present" if we're clearly in EXPERIENCE.
            if end != "present":
                continue

        summary = line

        # Strip the date range from the current line — this often
        # leaves the job title (format 1) or is empty (format 2).
        current_clean = _DATE_RANGE_RE.sub("", line).strip(" -–—|,")

        company: Optional[str] = None
        title: Optional[str] = None

        # Gather candidate context lines (skip section headers).
        prev_line = lines[i - 1] if i > 0 else ""
        next_line = lines[i + 1] if i + 1 < len(lines) else ""
        if _is_section_header(prev_line):
            prev_line = ""

        # --- Format 1: title on current line, company on next line ---
        if current_clean and _looks_like_title(current_clean):
            title = current_clean
            # The company could be on the NEXT line (e.g. "V4C.ai – ...")
            # OR on the PREVIOUS line (e.g. "Google Mountain View, CA"
            # on line N-1, "Software Engineer Oct 2016 – Present" on N).
            # Try the next line first — but only if it's not a bullet/
            # sub-bullet line (◦, •, ●, etc.) which is a description.
            company_found = False
            next_is_bullet = bool(next_line) and next_line.lstrip().startswith(("•", "●", "▪", "-", "*", "◦", "►", "➢"))
            if next_line and not _DATE_RANGE_RE.search(next_line) and not next_is_bullet:
                # Split on en-dash / em-dash / " at " / comma.
                parts = re.split(
                    r"\s+[–—-]\s+|\s+at\s+|,\s*",
                    next_line,
                    maxsplit=1,
                )
                parts = [p.strip() for p in parts if p.strip()]
                if parts:
                    company = parts[0]
                    # Strip trailing location like "Pune, India"
                    company = re.sub(r"\s+,.*$", "", company).strip()
                    company_found = True
            # If next line didn't yield a company (or was a bullet),
            # check the previous line.
            if not company_found and prev_line:
                prev_clean = _DATE_RANGE_RE.sub("", prev_line).strip(" -–—|,")
                # Strip trailing location like "Mountain View, CA".
                prev_clean = re.sub(r"\s*,\s*[A-Z][a-z]+,\s*[A-Z]{2}$", "", prev_clean).strip()
                prev_clean = re.sub(r"\s*,\s*[A-Z][a-z]+,\s*[A-Z][a-z]+$", "", prev_clean).strip()
                if prev_clean and not _looks_like_title(prev_clean) and not _is_section_header(prev_clean):
                    # Don't use bullet text as a company.
                    if not prev_clean.startswith(("•", "●", "▪", "-", "*", "◦", "►", "➢")):
                        company = prev_clean
        # --- Format 1b: company on current line (with dates), no title ---
        # Only trigger if the leftover text (after stripping the date
        # range) looks like a company name, NOT just a location.
        elif current_clean and not _looks_like_title(current_clean):
            cleaned = current_clean.strip(" ,")
            # Check if it's just a location (City, Country pattern).
            is_just_location = bool(
                re.match(r"^[A-Z][a-z]+,\s*[A-Z]{2}$", cleaned)
                or re.match(r"^[A-Z][a-z]+,\s*[A-Z][a-z]+$", cleaned)
            )
            if not is_just_location:
                company = current_clean
        # --- Format 2: company/title on previous line(s) ---
        if company is None and title is None and prev_line:
            candidate_clean = _DATE_RANGE_RE.sub("", prev_line).strip(" -–—|,")
            # Strip trailing location like "Bengaluru, India" or
            # "Pune, India" from the company line.
            candidate_clean = re.sub(r"\s*,\s*[A-Z][a-z]+,\s*[A-Z][a-z]+$", "", candidate_clean).strip()

            if candidate_clean:
                # First, try to split "Company — Title" or "Title, Company"
                # patterns on the previous line.
                parts = re.split(
                    r"\s+at\s+|,\s*|\s+--\s+|\s+—\s+|\s+ – \s+|\s+ -\s+",
                    candidate_clean,
                    maxsplit=1,
                )
                parts = [p.strip() for p in parts if p.strip()]

                if len(parts) == 2:
                    # Got both parts from the previous line.
                    if _looks_like_title(parts[0]):
                        title, company = parts[0], parts[1]
                    elif _looks_like_title(parts[1]):
                        company, title = parts[0], parts[1]
                    else:
                        # Neither looks like a title — assume first is company.
                        company, title = parts[0], parts[1]
                else:
                    # Single token on previous line. Check if it's a
                    # title or a company, and look 2 lines back for
                    # the other half.
                    if _looks_like_title(candidate_clean):
                        # Previous line is a title — company is 2 lines back.
                        title = candidate_clean
                        prev_prev_line = lines[i - 2] if i > 1 else ""
                        if _is_section_header(prev_prev_line):
                            prev_prev_line = ""
                        if prev_prev_line:
                            pp_clean = _DATE_RANGE_RE.sub("", prev_prev_line).strip(" -–—|,")
                            if pp_clean and not _looks_like_title(pp_clean):
                                company = pp_clean
                    else:
                        # Previous line is a company — title is 2 lines back.
                        company = candidate_clean
                        prev_prev_line = lines[i - 2] if i > 1 else ""
                        if _is_section_header(prev_prev_line):
                            prev_prev_line = ""
                        if prev_prev_line:
                            pp_clean = _DATE_RANGE_RE.sub("", prev_prev_line).strip(" -–—|,")
                            if pp_clean and _looks_like_title(pp_clean):
                                title = pp_clean
        # --- Fallback: use whatever is left on the current line ---
        elif current_clean:
            if _looks_like_title(current_clean):
                title = current_clean
            else:
                company = current_clean

        out.append(Experience(
            company=company or None,
            title=title or None,
            start=start,
            end=end,
            summary=summary or None,
        ))
    # Post-process: filter out entries where the "company" is clearly
    # not a real company (e.g. bullet text, "40 hours per week",
    # a sentence fragment). Keep entries that have at least a company
    # OR a title that looks plausible.
    filtered: list[Experience] = []
    for e in out:
        # Skip if company is a bullet line or starts with a bullet.
        if e.company and e.company.startswith(("•", "●", "▪", "►", "➢", "-", "*")):
            e.company = None
        # Skip if company looks like a sentence (too many words, has
        # lowercase articles/prepositions mid-string).
        if e.company and len(e.company.split()) > 8:
            e.company = None
        # Skip if company is a "hours per week" line.
        if e.company and "hours per week" in e.company.lower():
            e.company = None
        # Strip trailing location from company names:
        # "Google Mountain View, CA" → "Google Mountain View" (keep city)
        # But only strip the ", STATE_CODE" or ", COUNTRY" part, not the city.
        if e.company:
            # Strip ", CA" / ", NY" / ", GA" etc. (US state codes)
            e.company = re.sub(r",\s*[A-Z]{2}$", "", e.company)
            # Strip ", India" / ", United Kingdom" etc. (country names)
            e.company = re.sub(r",\s*[A-Z][a-z]+$", "", e.company)
            e.company = e.company.strip(" ,")
        # Keep the entry if it has at least a company or title.
        if e.company or e.title:
            filtered.append(e)
    return filtered


# ---------------------------------------------------------------------------
# Education extraction
# ---------------------------------------------------------------------------

_EDUCATION_KEYWORDS = ("University", "Institute", "College", "School", "Polytechnic",
                       "Academy", "Conservatory", "Seminary")
_EDUCATION_DEGREE_RE = re.compile(
    r"\b("
    r"(?:B\.?\s?Tech|B\.E|B\.Eng|B\.Sc|B\.S|B\.A|BS|BA|BTech|Bachelor[^,\n]*?)"
    r"|(?:M\.?\s?Tech|M\.E|M\.Eng|M\.Sc|M\.S|M\.A|MS|MA|MTech|Master[^,\n]*?)"
    r"|(?:Ph\.?\s?D\.?|Doctorate[^,\n]*?)"
    r")\b",
    re.IGNORECASE,
)
_EDUCATION_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def extract_education_from_text(text: str | None) -> list[Education]:
    """Extract education entries from free text.

    Strategy: split text into lines, find lines that contain a
    university keyword (University / Institute / College / School /
    Polytechnic). For each such line, pull out institution, degree,
    field-of-study, and end-year. If the degree is not on the same
    line, check the next line (common resume format: institution +
    year on line 1, degree + field on line 2).
    """
    if not text:
        return []
    out: list[Education] = []
    seen_keys: set[tuple] = set()
    lines = text.splitlines()

    for idx, line in enumerate(lines):
        line_stripped = line.strip()
        if not line_stripped:
            continue
        if not any(kw in line_stripped for kw in _EDUCATION_KEYWORDS):
            continue

        # Institution: the part of the line up to the first degree match,
        # the first 4-digit year, or the first comma/dash.
        deg_match = _EDUCATION_DEGREE_RE.search(line_stripped)
        # Find a split point: degree start, first year, or first comma/dash.
        split_idx = len(line_stripped)
        if deg_match:
            split_idx = min(split_idx, deg_match.start())
        # Also split on the first 4-digit year (e.g. "Heritage Institute
        # of Technology 2022–2026" → institution = "Heritage Institute
        # of Technology", year range = "2022–2026").
        year_match_in_line = _EDUCATION_YEAR_RE.search(line_stripped)
        if year_match_in_line:
            split_idx = min(split_idx, year_match_in_line.start())
        for sep in (",", "—", "--", " - ", " – ", " –"):
            pos = line_stripped.find(sep)
            if 0 < pos < split_idx:
                split_idx = pos
        institution = line_stripped[:split_idx].strip(" ,—-")
        if not institution:
            continue

        # If we split at a year, the "rest" starts from that year.
        rest = line_stripped[split_idx:]
        degree = deg_match.group(1).strip() if deg_match else None
        year = None
        ym = _EDUCATION_YEAR_RE.search(rest)
        if ym:
            try:
                # Take the LAST year in the range (end year) — e.g.
                # "2022–2026" → 2026.
                all_years = _EDUCATION_YEAR_RE.findall(rest)
                if all_years:
                    year = int(all_years[-1])
            except ValueError:
                year = None

        # If no degree on this line, scan backward AND forward up to 3
        # lines for a degree. PDF extraction can put the degree before
        # OR after the institution line:
        #   "B.Tech(Electronics & Communication Engineering)"  ← line N-1
        #   "West Bengal University Of Technology, Kolkata"     ← line N (has keyword)
        #   "08/2009 - 07/2013, 8.8/10"                        ← line N+1
        if not degree:
            # Scan backward first (degree before institution).
            for offset in (-1, -2, -3):
                prev_line_edu = lines[idx + offset].strip() if 0 <= idx + offset < len(lines) else ""
                if not prev_line_edu:
                    continue
                prev_deg = _EDUCATION_DEGREE_RE.search(prev_line_edu)
                if prev_deg:
                    degree = prev_deg.group(1).strip()
                    break
            # If still no degree, scan forward (degree after institution).
            if not degree:
                for offset in (1, 2, 3):
                    next_line = lines[idx + offset].strip() if idx + offset < len(lines) else ""
                    if not next_line:
                        continue
                    # Stop if we hit another institution or section header.
                    if any(kw in next_line for kw in _EDUCATION_KEYWORDS):
                        break
                    next_deg = _EDUCATION_DEGREE_RE.search(next_line)
                    if next_deg:
                        degree = next_deg.group(1).strip()
                        # Use this line as the "rest" for field extraction.
                        rest = next_line
                        deg_match = next_deg
                        # Re-search year on this line too.
                        if not year:
                            ym_next = _EDUCATION_YEAR_RE.search(next_line)
                            if ym_next:
                                try:
                                    year = int(ym_next.group(1))
                                except ValueError:
                                    pass
                        # Update ym to point into the new rest so field
                        # extraction indices are correct.
                        ym = _EDUCATION_YEAR_RE.search(rest)
                        break

        # If no year found yet, scan the next line for a year range
        # (e.g. "08/2009 - 07/2013, 8.8/10" on the line after institution).
        if not year:
            for offset in (1, 2):
                next_line = lines[idx + offset].strip() if idx + offset < len(lines) else ""
                if not next_line:
                    continue
                ym_next = _EDUCATION_YEAR_RE.search(next_line)
                if ym_next:
                    try:
                        # Take the LAST year in the range (end year).
                        all_years = _EDUCATION_YEAR_RE.findall(next_line)
                        if all_years:
                            year = int(all_years[-1])
                    except ValueError:
                        pass
                    break

        # Field: text between degree (if present) and year (if present),
        # stripped of separators. Best-effort. We re-search the degree
        # in `rest` (not line_stripped) so indices line up.
        field = None
        if deg_match:
            deg_in_rest = _EDUCATION_DEGREE_RE.search(rest)
            if deg_in_rest:
                after_deg = rest[deg_in_rest.end():]
                end_field = len(after_deg)
                if ym:
                    end_field = ym.start() - deg_in_rest.end()
                field = after_deg[:end_field].strip(" ,—-:|")
                # Aggressively strip leading punctuation/whitespace.
                field = field.lstrip(".,;: ").rstrip(".,;: ")
                # Strip leading "in " / "of " (common after degree names:
                # "B.Tech in Computer Science" → "Computer Science").
                field = re.sub(r"^(?:in|of)\s+", "", field, flags=re.IGNORECASE)
                # Strip trailing GPA / location artifacts.
                field = re.sub(r"\s*[;:]\s*GPA.*$", "", field, flags=re.IGNORECASE)
                field = re.sub(r"\s*GPA.*$", "", field, flags=re.IGNORECASE)
                # Strip trailing "City, Country" (e.g. "Kolkata, India").
                field = re.sub(r"\s+[A-Z][a-z]+,\s*[A-Z][a-z]+$", "", field)
                field = re.sub(r"\s+[A-Z][a-z]+,\s*[A-Z]{2}$", "", field)  # "City, US"
                # Strip trailing month names that bled in from date ranges
                # (e.g. "Science in Computer Science Aug" → "Science in Computer Science").
                field = re.sub(r"\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?:ember|ruary|ch|il|e|ust|tember|ober)?$",
                               "", field, flags=re.IGNORECASE)
                field = field.strip(".,;: ")
                if not (2 <= len(field) <= 60):
                    field = None

        key = (institution.lower(), (degree or "").lower(), year)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        out.append(Education(
            institution=institution or None,
            degree=degree or None,
            field=field or None,
            end_year=year,
        ))
    return out


# ---------------------------------------------------------------------------
# Helper: attach provenance with a one-liner
# ---------------------------------------------------------------------------


def make_provenance(
    field: str,
    source: str,
    method: str,
    confidence: float,
    raw_value: Any = None,
    note: str | None = None,
) -> Provenance:
    return Provenance(
        field=field,
        source=source,
        method=method,
        confidence=confidence,
        raw_value=raw_value,
        note=note,
    )


# Re-export the SourceRecord so normalizer modules can import from one place.
__all__ = [
    "SourceRecord", "Skill", "Location", "Links", "Experience", "Education", "Provenance",
    "normalize_phone", "normalize_date", "normalize_year", "normalize_country",
    "normalize_email", "normalize_name", "canonicalize_skill", "canonicalize_skills",
    "extract_emails_from_text", "extract_phones_from_text", "extract_links_from_text",
    "infer_years_experience", "extract_experience_from_text", "extract_education_from_text",
    "make_provenance",
]
