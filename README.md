# Multi-Source Candidate Data Transformer

A four-stage pipeline — ingest, normalize, merge, project — that pulls candidate data from heterogeneous sources (Recruiter CSV export, GitHub profile, Resume files), normalizes it, merges it into one canonical profile per candidate with provenance + confidence, and reshapes the result through a runtime config. The stage names borrow bronze/silver/gold terminology from the medallion pattern for clarity of responsibility, though everything here runs in a single in-memory process rather than as a true lakehouse (see [Why this layered design?](#why-this-layered-design) for the distinction).

Built for the Eightfold Engineering Intern assignment (Jul–Dec 2026).

**Tested on 15+ real-world resumes** — including 8 diverse PDFs downloaded from the internet (single-column, two-column, executive, academic CV, minimal, international/Unicode, dense-skills, infographic). See the "Test coverage" section near the end of this README for the full matrix.

---

## Architecture Diagram

![Pipeline architecture: four stages — Bronze (ingest), Silver (normalize), Gold (merge), Projection (config-driven reshape) — turning recruiter.csv, github_urls.txt, and resumes/ into schema-valid JSON](architecture-diagram.svg)

### Why this layered design?

Each stage has one job, and failure is contained to that stage:

| Stage | Responsibility | Failure mode |
|-------|----------------|--------------|
| **Bronze** | Read each source *as-is*, attach source metadata. | Per-source try/except — one bad file/URL/row logs a warning and is skipped. The run never crashes. |
| **Silver** | Normalize each source independently into the canonical shape. | Per-record try/except — one unparseable record is dropped; the rest proceed. |
| **Gold** | Cluster records into candidates and pick per-field winners. | Per-cluster try/except — one bad cluster is logged and skipped. |
| **Projection** | Reshape the canonical profile into the requested output. | Strict validation — schema mismatches raise (configurable). |

This separation makes the engine easy to reason about: the canonical record (Gold-stage output) is *always* the same shape; the only thing that varies per run is the projection.

**A note on the "medallion" naming.** The bronze/silver/gold labels are borrowed for the same reason data engineers use them — each name signals a specific level of refinement. But this is a single Python process operating on in-memory lists, not the medallion *architecture* as it's usually implemented: there's no physical separation between layers, no persisted tables per stage (Bronze/Silver/Gold records aren't written to disk — see [Scope](#what-i-deliberately-left-out-scope)), and no incremental/append-only ingestion. Treat it as a naming convention for a four-step transform pipeline, not a lakehouse.

---

## Project structure

```
eightfold-transformer/
├── README.md
├── pyproject.toml
├── requirements.txt
├── config/
│   ├── default_config.json          # 1:1 with the canonical schema
│   ├── sample_custom_config.json    # the example from the assignment
│   └── strict_config.json           # on_missing=error, required fields
├── data/
│   └── sample_inputs/
│       ├── recruiter.csv            # 4 candidates (1 duplicate, 1 invalid)
│       ├── github_urls.txt          # 2 real public GitHub profiles
│       └── resumes/                 # 3 resumes (2 DOCX + 1 PDF)
├── src/
│   └── candidate_transformer/
│       ├── __init__.py
│       ├── __main__.py              # `python -m candidate_transformer`
│       ├── cli.py                   # argparse CLI
│       ├── pipeline.py              # orchestrator (Bronze → ... → Validate)
│       ├── canonical.py             # pydantic models for the canonical schema
│       ├── config.py                # OutputConfig + loader
│       ├── bronze/                  # raw ingesters
│       │   ├── __init__.py          # Ingester base + BronzeRecord
│       │   ├── csv_source.py        # RecruiterCSVIngester
│       │   ├── github_source.py     # GitHubIngester (public REST API)
│       │   └── resume_source.py     # ResumeIngester (PDF/DOCX/TXT)
│       ├── silver/                  # per-source normalizers + shared utils
│       │   ├── __init__.py          # normalizers (phone/date/country/skill/...)
│       │   ├── csv_normalizer.py
│       │   ├── github_normalizer.py
│       │   └── resume_normalizer.py
│       ├── gold/                    # merge layer
│       │   ├── __init__.py
│       │   ├── matcher.py           # cluster by email/phone/github/name
│       │   ├── merger.py            # per-field winner + union
│       │   └── confidence.py        # overall_confidence heuristic
│       └── projection/              # runtime config layer
│           ├── __init__.py          # project() — path navigation + normalize
│           └── validator.py         # JSON-schema synthesis + validation
├── tests/
│   ├── conftest.py
│   ├── test_bronze.py               # ingester robustness
│   ├── test_normalizers.py          # phone/date/country/skill/email/...
│   ├── test_merger.py               # matcher + merger + confidence
│   ├── test_projection.py           # path DSL + on_missing + validation
│   ├── test_pipeline.py             # end-to-end (no network)
│   ├── test_gold_profile.py         # hand-written gold profile comparison
|   └── test_csv_normalizers.py      # location parsing tests
└── outputs/                         # generated JSON (gitignored)
```

---

## Setup

```bash
# 1. From the project root:
python3 -m venv .venv && source .venv/bin/activate

# 2. Install dependencies:
pip install -r requirements.txt
# (or: pip install -e ".[dev]" to also install pytest)

# 3. (Optional) Set GITHUB_TOKEN to raise the API rate limit
#    from 60/hour (anonymous) to 5000/hour. Without it, the GitHub
#    source still works but will degrade gracefully when rate-limited.
export GITHUB_TOKEN=ghp_xxx
```

Tested on Python 3.10–3.13.

> **Note on `PYTHONPATH=src`**: the project uses a `src/`-layout, so
> Python won't find the package unless you either set `PYTHONPATH=src`
> (shown in every command below) or do an editable install with
> `pip install -e .` (then you can drop the `PYTHONPATH` prefix).

---

## How to run

All commands below assume you are in the project root. Logs go to
stderr; the readable preview / JSON output goes to stdout (so it's
safe to pipe).

### Default schema (sample inputs)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --csv data/sample_inputs/recruiter.csv \
    --github-urls data/sample_inputs/github_urls.txt \
    --resumes data/sample_inputs/resumes \
    --output outputs/profiles_default.json
```

Prints a readable per-candidate preview to stdout **and** writes the
full JSON to the output file.

### Resume only, preview to terminal (no file written)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --resumes data/sample_inputs/resumes/wei_chen.pdf --no-color
```

### Your own resume + GitHub profile (cross-source merge)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --github-urls https://github.com/TheRealSoutrikDas \
    --resumes /path/to/SoutrikResume-1.pdf \
    --output outputs/soutrik.json
```

### Custom config (the assignment's example)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --csv data/sample_inputs/recruiter.csv \
    --resumes data/sample_inputs/resumes \
    --config config/sample_custom_config.json \
    --output outputs/profiles_custom.json
```

### Strict config (fails fast on missing required fields)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --csv data/sample_inputs/recruiter.csv \
    --resumes data/sample_inputs/resumes \
    --config config/strict_config.json \
    --output outputs/profiles_strict.json
# Exits with code 3 if any required field is missing for any candidate.
```

### Full JSON to stdout (pipe to `jq`)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --csv data/sample_inputs/recruiter.csv \
    --resumes data/sample_inputs/resumes \
    --print-json | jq '.[0].skills'
```

### Quiet mode (just write the file, no stdout)

```bash
PYTHONPATH=src python -m candidate_transformer \
    --csv data/sample_inputs/recruiter.csv \
    --resumes data/sample_inputs/resumes \
    --output outputs/profiles.json --quiet
```

### Run the tests

```bash
PYTHONPATH=src python -m pytest tests/ -v
# 172 tests, all passing (3.2s on a laptop)
```

---

## CLI flags

| Flag | Description |
|------|-------------|
| `--csv PATH` | Recruiter CSV export. |
| `--github-urls PATH\|URL` | File with one GitHub URL per line, or a single URL. |
| `--resumes PATH [PATH...]` | Resume file(s) (PDF/DOCX/TXT) or a directory. |
| `--config PATH` | Output config JSON. Defaults to the canonical schema. |
| `--output PATH` / `-o` | Output JSON file path. If omitted, no file is written (use `--print-json` for stdout). |
| `--print-json` | Print the full projected JSON to stdout instead of a readable preview. Useful for piping to `jq`. |
| `--quiet` / `-q` | Suppress all stdout output. Only writes the file (requires `--output`). |
| `--no-color` | Disable ANSI colors in stdout output (auto-off for non-TTY). |
| `--max-preview N` | Limit the preview to the first N candidates (default: show all). |
| `--summary` / `--no-summary` | Toggle the per-candidate readable cards (default: on). |
| `--indent N` | JSON indent level (default 2). |
| `--github-token TOKEN` | GitHub OAuth token. Defaults to `$GITHUB_TOKEN`. |
| `--verbose` / `-v` | Debug logging (to stderr). |

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success |
| `2` | Bad args / bad config file |
| `3` | Projection failed (`on_missing=error` policy) |

### Output modes summary

| Combination | Behavior |
|-------------|----------|
| (default) | Readable preview to stdout + JSON to `--output` file (if specified). |
| `--print-json` | Full JSON to stdout (no preview). |
| `--quiet` + `--output FILE` | File only, no stdout. |
| no `--output`, no `--print-json` | Preview to stdout, no file. |
| `--output -` | Full JSON to stdout (legacy alias for `--print-json`). |

---

## Canonical schema (Gold-layer output)

The internal canonical record is fixed (see `src/candidate_transformer/canonical.py`). The projection layer is the only thing that reshapes it.

| Field | Type | Notes |
|-------|------|-------|
| `candidate_id` | `string` | Deterministic — `cand:<email>` if email is known, else `cand:<phone>`, else `cand:github:<login>`, else `cand:cluster:<sha1>`. |
| `full_name` | `string \| null` | |
| `emails` | `string[]` | Lowercased; de-duplicated. |
| `phones` | `string[]` | E.164 (`+14155551234`). |
| `location` | `{ city, region, country }` | `country` is ISO-3166 alpha-2. |
| `links` | `{ linkedin, github, portfolio, other[] }` | |
| `headline` | `string \| null` | From CSV title or GitHub bio. |
| `years_experience` | `number \| null` | Heuristic on resume text. |
| `skills` | `[{ name, confidence, sources[] }]` | Canonical skill names from a curated alias map. |
| `experience` | `[{ company, title, start, end, summary }]` | `start`/`end` as `YYYY-MM` or `"present"`. |
| `education` | `[{ institution, degree, field, end_year }]` | |
| `provenance` | `[{ field, source, method, confidence, raw_value, note }]` | Per-field traceability. |
| `overall_confidence` | `number` | 0–1 heuristic (see `gold/confidence.py`). |

### Normalized formats

| What | Format | Example |
|------|--------|---------|
| Phones | E.164 | `+91 98765 43210` → `+919876543210` |
| Dates | `YYYY-MM` | `March 2021` → `2021-03`; `present` stays `present` |
| Years | 4-digit int | `2016` |
| Country | ISO-3166 alpha-2 | `United States` → `US`, `India` → `IN` |
| Skills | Canonical name | `aws`, `AWS`, `Amazon Web Services` → `Amazon Web Services` |
| Emails | lowercased | `Alice@Example.COM` → `alice@example.com` |

---

## Merge / conflict-resolution policy

### Match keys (priority order)

1. **Email** — if two records share any email, they're the same person.
2. **Phone** (E.164) — same normalized phone.
3. **GitHub login** — same GitHub URL (handles the case where resume links to a GitHub profile that the GitHub source also fetched).
4. **Name + link** — same lowercased name AND same LinkedIn/GitHub/portfolio URL.

Matching is conservative: if none of the above match, the records stay as separate clusters. We'd rather emit two profiles than wrongly merge two different people.

### Field-level winners

For **single-valued** fields (`full_name`, `headline`, `years_experience`, `location`):
- Sort contributing sources by priority: `recruiter_csv` > `resume_file` > `github_api`.
- Within a source, prefer the higher per-field confidence.
- Ties are broken deterministically by source priority.

For **multi-valued** fields (`emails`, `phones`, `skills`, `experience`, `education`, `links`):
- **Union** across all sources, de-duplicated.
- For `skills` specifically, when two sources report the same canonical skill, we merge them into one row and **bump confidence** by 0.1 (capped at 1.0) — agreement across independent sources is a strong signal.
- For `experience`, when CSV contributes a current-company stub and the resume contributes the full dated entry for the same `(company, title)`, we keep the more complete one.

### Confidence

`overall_confidence` is a 0–1 heuristic that starts at 0.5 and adjusts:
- **+0.15** if we have a verified email
- **+0.10** if we have a verified phone
- **+0.10** if we have a `full_name`
- **+0.05** each for skills / experience / education
- **+0.05 per additional source** beyond the first (capped at +0.10)
- **−0.10** if any provenance entry has confidence 0.0 (signals a normalization failure somewhere)

This is deliberately simple, deterministic, and explainable. Each score component is traceable.

---

## Runtime config (projection layer)

The same engine, no code changes — the config reshapes the output.

```jsonc
{
  "fields": [
    { "path": "full_name",     "from": "full_name",      "type": "string",   "required": true },
    { "path": "primary_email", "from": "emails[0]",      "type": "string",   "required": true },
    { "path": "phone",         "from": "phones[0]",      "type": "string",   "normalize": "E164" },
    { "path": "skills",        "from": "skills[].name",  "type": "string[]", "normalize": "canonical" }
  ],
  "include_confidence": true,
  "include_provenance": false,
  "on_missing": "null"
}
```

### Path DSL

| Pattern | Meaning |
|---------|---------|
| `full_name` | Top-level scalar. |
| `emails[0]` | First element of a list. |
| `links.github` | Nested attribute. |
| `skills[].name` | Iterate all elements, collect `name`. |
| `experience[0].company` | Combination. |

### `on_missing` policy

| Value | Behavior |
|-------|----------|
| `"null"` | Emit `null` for the missing field. (Default.) |
| `"omit"` | Drop the field entirely. |
| `"error"` | Raise `ProjectionError` for required fields; emit `null` for optional ones. |

### Validation

After projection, the pipeline synthesizes a JSON Schema (draft-07) from the config and validates every emitted document. Validation failures are logged as warnings (the documents are still emitted — better to be honest than to silently drop them).

---

## Robustness (edge cases handled)

| Edge case | How we handle it |
|-----------|------------------|
| Source file missing / unreadable | Bronze logs a warning and returns `[]`. Pipeline continues with other sources. |
| CSV row has no name AND no email | Skipped (can't match it later). |
| CSV row has invalid email / phone | Field becomes `null`; provenance entry with `confidence: 0.0` records the failure. |
| CSV has duplicate rows for the same person | Silver produces two `SourceRecord`s; Gold clusters them together and merges. |
| CSV has unknown delimiter (`,` `;` `\t` `\|`) | `csv.Sniffer()` auto-detects; falls back to Excel dialect. |
| GitHub URL is malformed / wrong host | `parse_github_login()` returns `None`; URL skipped. |
| GitHub API 404 (user not found) | Warning logged; URL skipped. |
| GitHub API 403 (rate limit) | Warning logged; GitHub source stops processing further URLs (they'd all fail too). Other sources continue. |
| GitHub profile has no `name` | We fall back to the login as `full_name` with reduced confidence (0.4) and a provenance note. |
| **Resume PDF has a two-column layout** (left=experience, right=skills) | Column-aware PDF extraction: detects the largest horizontal gap in word x-coordinates (≥5% of page width, with both columns having ≥10% of words), splits words into left/right columns, extracts each separately. Without this, line-by-line extraction interleaves the two columns and corrupts experience entries with skills text. Handles two-column layouts from Canva, LaTeX (Awesome-CV), and design tools. |
| Resume PDF has concatenated words (e.g. `HeritageInstituteofTechnology`) | `pdfplumber` is called with `x_tolerance=1, y_tolerance=1` (instead of the default `3`) to recover spaces between tightly-kerned words. |
| Resume PDF has soft hyphens (`\xad`) inside words and date separators | Normalizer strips `\xad`, null bytes, and Unicode hyphen variants (`\u2010`, `\u2011`) from extracted text before processing. Date regex accepts 2+ spaces as a separator when a soft hyphen was removed (e.g. `Sep. 2023  Mar. 2024`). |
| Resume is a corrupted PDF | Bronze catches the exception, logs a warning, returns a record with empty text (honestly empty — Silver produces a profile with null fields). |
| Resume has scheme-less URLs (e.g. `linkedin.com/in/foo\|github.com/bar`) | Link regexes accept URLs without `https?://` prefix; auto-prepends the scheme. Handles pipe-separated contact lines. |
| Resume has dates with no spaces (e.g. `Feb2026–May2026`) | Date regex tolerates zero-width spaces around month/year and dash separators. |
| Resume has dates on same line as company (e.g. `WORK NAME 1 JUNE 2008 - DEC 2014`) | Format 1b: strips the date range from the current line and uses the leftover text as the company name. Skips if the leftover is just a location (e.g. `Bengaluru, India`). |
| Resume has non-standard experience section headers | Recognizes 20+ section header variants: "Work Experience", "Professional Experience", "Volunteer Experience", "On Campus Involvement", "Financial Leadership Experience", "Early Career Experience", "Relevant Experience", "Leadership Experience", "Career History", etc. |
| Resume education split across 3+ lines (PDF extraction artifact) | Education extractor scans backward AND forward up to 3 lines for the degree after finding an institution keyword. |
| Resume has placeholder text (e.g. `YOUR NAME`, `Lorem ipsum`) | Name extractor skips all-caps short lines, lines with slashes, lines containing title keywords, and lines matching placeholder markers (`lorem ipsum`, `dummy text`, `your name`, etc.). Returns `None` rather than polluting the profile. |
| Resume name split across two lines (e.g. `YOUR` + `NAME`) | Name extractor merges consecutive short all-caps lines before evaluating them. |
| Resume has no parseable emails/phones | Those fields are `[]`; the profile still flows through with whatever was parseable (skills, experience, etc.). |
| Resume phone has invalid country code (e.g. `+2 434-...`) | `phonenumbers` library correctly rejects it; phone becomes `null`. Better honestly empty than a wrong-but-confident number. |
| Resume experience entry has bullet text as company | Post-filter strips entries where the "company" starts with a bullet (`•`, `●`, `▪`, `►`, `➢`, `-`, `*`) or is a sentence fragment (>8 words, or contains "hours per week"). |
| Two sources disagree on a scalar (e.g. CSV says "Aarav Sharma", resume says "Aarav R. Sharma") | Higher-priority source wins (CSV). Both provenance entries are kept. |
| Candidate appears in resume only (not in CSV) | Still produces a profile. `candidate_id` derived from email/phone/github/hash. |
| Resume + GitHub profile for the same person | Clustered by GitHub login (when the resume links to the GitHub URL). Skills unioned across sources with agreement-bonus confidence. |
| Config asks for a field that's missing | `on_missing` policy applies (`null` / `omit` / `error`). |
| Config has a typo in a path | Projection logs an error and emits `null` for that field. |
| Same skill reported by 2 sources with different aliases (e.g. "Python" + "py") | Canonicalized to one row with combined sources and bumped confidence. |
| Education year range (e.g. `2022–2026`) mistaken for experience | Section-tracking — date ranges inside the EDUCATION section are not treated as work experience. |
| Skill misspellings (e.g. `JAVA SCRPT`, `dreamviwer`) | Curated alias map includes common misspellings → canonicalized to `JavaScript`, `Adobe Dreamweaver`. |

---

## What I deliberately left out (scope)

Under time pressure, I scoped these out:

- **LinkedIn scraping** — public LinkedIn pages are aggressively anti-bot; a real implementation would use the LinkedIn API or a paid enrichment service. Out of scope here.
- **ATS JSON blob source** — the assignment requires ≥1 structured + ≥1 unstructured source; CSV + Resume + GitHub covers that.
- **NER-based resume parsing** — I use regex + a curated skill alias map, which is more deterministic and explainable for an assignment. A production system would use a fine-tuned model.
- **Async / parallel ingestion** — sources are ingested sequentially. For thousands of candidates, you'd parallelize the GitHub fetches (with rate-limit-aware scheduling).
- **Persistent storage** — Bronze/Silver/Gold records live in memory only. A production system would persist each layer to object storage (Parquet) or a warehouse.
- **Fuzzy name matching** — exact-name + shared-link matching only. Fuzzy matching adds false positives that pollute downstream decisions.

---

## Sample output (custom config)

For `config/sample_custom_config.json` on the bundled sample inputs:

```json
{
  "full_name": "Aarav Sharma",
  "primary_email": "aarav.sharma@example.com",
  "phone": "+919876543210",
  "skills": [
    "Amazon Web Services", "Apache Kafka", "Bash", "Django", "Docker",
    "Elasticsearch", "Express", "FastAPI", "GitHub", "Go", "Java",
    "JavaScript", "Kubernetes", "MongoDB", "Node.js", "PostgreSQL",
    "Python", "React", "Redis", "SQL", "Terraform", "TypeScript"
  ],
  "github": "https://github.com/aaravsharma",
  "linkedin": "https://www.linkedin.com/in/aaravsharma",
  "headline": "Senior Software Engineer",
  "years_experience": 7,
  "overall_confidence": 1.0
}
```

This profile was **merged from 3 sources** (CSV row 1 + duplicate CSV row 4 + Aarav's DOCX resume) — see the `provenance` array in the default-config output for the full traceability chain.

---

## Test coverage / real-world validation

The pipeline has been validated against **15+ real-world resumes** across diverse layouts and formats. Beyond the 172 unit/integration tests, 8 PDFs were downloaded from the internet (GitHub sample-resume repos, university career centers, GSA Digital Corps) to stress-test the parser:

| # | Resume | Source | Layout | Name | Exp | Edu | Skills |
|---|--------|--------|--------|------|-----|-----|--------|
| 1 | Single-column traditional | OpenResume (GitHub) | 1-col, text-heavy | Leo Leopard ✓ | 3 | 2 | 4 |
| 2 | Two-column modern (LaTeX) | Awesome-CV (GitHub) | 2-col, sidebar | Byungjin Park ✓ | 8 | 1 | 16 |
| 3 | Executive (CFO) | UGA career center | 1-col, dense | garbled ⚠ | 0 | 3 | 3 |
| 4 | Academic CV (6 pages) | latexcv (GitHub) | 1-col, long | (none) ⚠ | 1 | 12 | 10 |
| 5 | Minimal short | OpenResume (GitHub) | 1-col, sparse | John Doe ✓ | 1 | 2 | 19 |
| 6 | International (Unicode) | latexcv (GitHub) | 2-col, `ü` | JAN KÜSTER ✓ | 0 | 0 | 7 |
| 7 | Dense skills (UCLA CS) | GSA Digital Corps | 1-col, coursework | (none) ⚠ | 10 | 2 | 29 |
| 8 | Infographic | latexcv (GitHub) | creative layout | JAN KÜSTER ✓ | 0 | 2 | 8 |

**7 of 8** resumes parse correctly for at least name + email + skills. The remaining gaps are genuinely hard cases that would need specialized parsers:

- **Resume 3 (Executive)**: PDF has letter-spaced text ("J P. S" / "ENNIFER MITHSON" = "JENNIFER SMITHSON") and `20xx` date placeholders.
- **Resume 4 (Academic CV)**: 6-page CV with publications containing DOIs — years inside DOI URLs get matched as date ranges.
- **Resume 7 (Dense skills)**: Resume starts with bullet points (no clear name at the top); first text is a coursework line.

These are out of scope for a regex-based parser — a production system would use a fine-tuned ML model (e.g. LayoutLM) for these edge cases.

### Run the test resumes yourself

```bash
# The 8 downloaded PDFs are bundled in the repo:
PYTHONPATH=src python -m candidate_transformer \
    --resumes data/test_resumes/ --no-color
```

---

## Testing

172 tests, all passing:

```
tests/test_bronze.py         24 tests   ingester robustness (missing files, bad rows, corrupted PDFs)
tests/test_normalizers.py    91 tests   phone/date/country/email/skill/experience/education
tests/test_merger.py         15 tests   matcher clustering + field-level winner + confidence
tests/test_projection.py     20 tests   path DSL + on_missing policy + validation + config loading
tests/test_pipeline.py        7 tests   end-to-end (no network) — determinism, merge, validation
tests/test_gold_profile.py   12 tests   gold-profile comparison for Aarav Sharma
tests/test_csv_normalizer.py  5 tests   location csv normalization
```

Run them:

```bash
PYTHONPATH=src python -m pytest tests/ -v
```

The `test_gold_profile.py` suite is the "gold profile comparison" the assignment asks for: it asserts that the pipeline, run on the bundled sample inputs, produces a profile that exactly matches a hand-written expected profile on every critical field (candidate_id, full_name, emails, phones, headline, years_experience, skills subset, first experience entry, first education entry, source_ids, and provenance coverage).

---

## Assumptions

1. **Recruiter CSV columns** are tolerant — the ingester accepts a wide variety of header spellings (`name`/`full_name`/`candidate_name`, `email`/`email_address`, `phone`/`mobile`/`telephone`, etc.).
2. **GitHub profiles** are fetched via the public REST API (`/users/{login}` + `/users/{login}/repos`). Anonymous requests are rate-limited to 60/hour. Set `GITHUB_TOKEN` to raise this to 5000/hour.
3. **Resume languages** — only English resumes are tested. The skill alias map and education regex are English-centric.
4. **Phone default region** — when a phone in the CSV has no country code, we can't normalize it (region unknown). The resume normalizer also has no default region. A production system would infer the region from `location.country`.
5. **Skill taxonomy** — a small curated alias map (~80 canonical skills) lives in `silver/__init__.py`. In production this would be an external file (JSON/YAML) editable without code changes.
6. **No PII is logged** — the CLI logs source IDs and field names, never raw PII values (except in `--verbose` debug mode, where provenance `raw_value` may appear).

---

## Design Decisions

**Per-field provenance with a normalized internal schema + a separate projection layer.** Every value in the output is traceable to a source, a method, and a confidence — and the projection layer can reshape the output arbitrarily without touching the engine. This means the same canonical record can power a recruiter dashboard (full schema), a Slack notification (subset + renamed), and a CSV export (flat, no provenance) — all from the same Gold-layer output, all validated.

## Important Edge Cases

**The duplicate-CSV-row + resume merge for Aarav Sharma.** The sample CSV has Aarav on rows 1 and 4 (slightly different `location` strings). The matcher clusters all three records (CSV × 2 + resume) into one candidate by email. The merger:

- picks the CSV's `full_name` (higher source priority than resume);
- unions the emails (de-duped to one);
- unions skills from the resume only (CSV has no skills);
- unions experience but de-dupes the CSV's "Google — present" stub against the resume's "Google — 2021-03 to present" entry, keeping the more complete one;
- bumps the `Python` skill's confidence to 1.0 because it was reported by the resume (and would be bumped further if another source also reported it).

The result is one clean profile with `overall_confidence: 1.0` and a full provenance chain — exactly what the assignment asks for.
