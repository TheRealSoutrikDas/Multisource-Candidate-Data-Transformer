"""Command-line interface.

Usage examples
--------------
Default schema (writes JSON to file + prints a readable preview):

    python -m candidate_transformer \\
        --csv data/sample_inputs/recruiter.csv \\
        --github-urls data/sample_inputs/github_urls.txt \\
        --resumes data/sample_inputs/resumes \\
        --output outputs/profiles_default.json

Custom config:

    python -m candidate_transformer \\
        --csv data/sample_inputs/recruiter.csv \\
        --resumes data/sample_inputs/resumes \\
        --config config/sample_custom_config.json \\
        --output outputs/profiles_custom.json

Print full JSON to stdout instead of a preview:

    python -m candidate_transformer \\
        --csv data/sample_inputs/recruiter.csv \\
        --resumes data/sample_inputs/resumes \\
        --print-json

Output behavior
---------------
* By default, the CLI prints a **readable per-candidate preview** to
  stdout (so you can see what was produced) AND writes the full JSON
  to the ``--output`` file (if specified).
* ``--print-json`` switches stdout to the full JSON payload (useful
  for piping to ``jq`` or another tool).
* ``--quiet`` suppresses the preview — only writes the file.
* ``--no-color`` disables ANSI colors (auto-detected for non-TTY).
* All logging goes to stderr, so stdout is always clean JSON or
  preview text — never mixed.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from .pipeline import CandidateTransformerPipeline, PipelineInputs


# ---------------------------------------------------------------------------
# ANSI colors — minimal, works on any terminal. Auto-disabled for non-TTY
# or when --no-color is passed.
# ---------------------------------------------------------------------------

class _Color:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.reset = "\033[0m" if enabled else ""
        self.bold = "\033[1m" if enabled else ""
        self.dim = "\033[2m" if enabled else ""
        self.green = "\033[32m" if enabled else ""
        self.yellow = "\033[33m" if enabled else ""
        self.red = "\033[31m" if enabled else ""
        self.blue = "\033[34m" if enabled else ""
        self.cyan = "\033[36m" if enabled else ""
        self.magenta = "\033[35m" if enabled else ""
        self.white = "\033[37m" if enabled else ""

    def wrap(self, color: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"{color}{text}{self.reset}"


def _confidence_color(c: _Color, conf: float) -> str:
    if conf >= 0.85:
        return c.green
    if conf >= 0.65:
        return c.yellow
    return c.red


# ---------------------------------------------------------------------------
# Logging setup — all logs to stderr so stdout stays clean
# ---------------------------------------------------------------------------

def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="candidate-transformer",
        description=(
            "Multi-Source Candidate Data Transformer — ingests recruiter CSV, "
            "GitHub profiles, and resume files, normalizes them, merges them "
            "into canonical candidate profiles, and projects the result through "
            "a runtime config."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  # Default schema, write to file + preview to stdout\n"
            "  python -m candidate_transformer --csv r.csv --resumes resumes/ -o out.json\n\n"
            "  # Custom config, full JSON to stdout (pipe to jq)\n"
            "  python -m candidate_transformer --csv r.csv --config cfg.json --print-json | jq .\n\n"
            "  # Quiet mode — only write the file\n"
            "  python -m candidate_transformer --csv r.csv --resumes resumes/ -o out.json --quiet\n"
        ),
    )
    # Inputs
    p.add_argument("--csv", type=str, default=None,
                   help="Path to recruiter CSV export.")
    p.add_argument("--github-urls", type=str, default=None,
                   help="Path to a file with one GitHub profile URL per line, "
                        "OR a single GitHub URL.")
    p.add_argument("--resumes", type=str, nargs="+", default=None,
                   help="Path(s) to resume files (PDF/DOCX/TXT) or a directory "
                        "containing them.")

    # Config + output
    p.add_argument("--config", type=str, default=None,
                   help="Path to output config JSON. If omitted, the default "
                        "canonical schema is used.")
    p.add_argument("--output", "-o", type=str, default=None,
                   help="Output JSON file path. If omitted, no file is written "
                        "(use --print-json for stdout).")
    p.add_argument("--print-json", action="store_true",
                   help="Print the full projected JSON to stdout (instead of a "
                        "readable preview). Useful for piping to jq.")
    p.add_argument("--indent", type=int, default=2,
                   help="JSON indent level (default: 2).")

    # Display
    p.add_argument("--summary", action="store_true", default=True,
                   help="Print a per-candidate readable summary to stdout "
                        "(default: on). Use --no-summary to disable.")
    p.add_argument("--no-summary", dest="summary", action="store_false",
                   help="Disable the per-candidate readable summary.")
    p.add_argument("--quiet", "-q", action="store_true",
                   help="Suppress all stdout output. Only writes the file "
                        "(requires --output).")
    p.add_argument("--no-color", action="store_true",
                   help="Disable ANSI colors in stdout output.")
    p.add_argument("--max-preview", type=int, default=None,
                   help="Limit the preview to the first N candidates "
                        "(default: show all).")

    # Misc
    p.add_argument("--github-token", type=str, default=None,
                   help="GitHub OAuth token (raises API rate limit). "
                        "Defaults to $GITHUB_TOKEN.")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Enable debug logging (to stderr).")
    return p


# ---------------------------------------------------------------------------
# Preview rendering
# ---------------------------------------------------------------------------

def _render_banner(c: _Color, n_profiles: int, config_name: str) -> str:
    line = c.wrap(c.cyan, "=" * 72)
    title = c.wrap(c.bold + c.cyan, f"  Candidate Transformer  —  {n_profiles} profile(s)")
    sub = c.wrap(c.dim, f"  config: {config_name}")
    return f"{line}\n{title}\n{sub}\n{line}"


def _render_profile_card(c: _Color, profile: Any, projected: dict[str, Any], idx: int, total: int) -> str:
    """Render one profile as a readable card."""
    lines: list[str] = []

    # Header: index, name, candidate_id
    header_num = c.wrap(c.dim, f"[{idx}/{total}]")
    name = projected.get("full_name") or profile.full_name or "(unknown)"
    name_str = c.wrap(c.bold + c.white, name)
    cid_str = c.wrap(c.dim, f"  ({profile.candidate_id})")
    lines.append(f"{header_num} {name_str}{cid_str}")

    # Confidence bar
    conf = profile.overall_confidence
    conf_color = _confidence_color(c, conf)
    bar_filled = int(conf * 20)
    bar = "█" * bar_filled + "░" * (20 - bar_filled)
    pct = f"{conf * 100:.0f}%"
    lines.append(f"     {c.wrap(conf_color, bar)} {c.wrap(conf_color, pct)} confidence")

    # Sources
    if profile.source_ids:
        src_str = c.wrap(c.magenta, ", ".join(profile.source_ids))
        lines.append(f"     {c.wrap(c.dim, 'sources:')} {src_str}")

    # Key fields (from the projected dict so it respects the config)
    def _field(label: str, key: str, fmt: str = "{val}") -> str | None:
        val = projected.get(key)
        if val is None or (isinstance(val, (list, dict, str)) and len(val) == 0):
            return None
        if isinstance(val, list):
            val_str = ", ".join(str(v) for v in val[:8])
            if len(val) > 8:
                val_str += f"  (+{len(val) - 8} more)"
        elif isinstance(val, dict):
            val_str = json.dumps(val, ensure_ascii=False, default=str)
        else:
            val_str = str(val)
        return f"     {c.wrap(c.dim, label + ':')} {val_str}"

    for line in [
        _field("email", "emails"),
        _field("primary_email", "primary_email"),
        _field("phone", "phones"),
        _field("phone", "phone"),
        _field("headline", "headline"),
        _field("years_exp", "years_experience"),
        _field("github", "github"),
        _field("linkedin", "linkedin"),
        _field("location", "location"),
    ]:
        if line:
            lines.append(line)

    # Skills (special handling — could be list of strings or list of objects)
    skills = projected.get("skills")
    if skills:
        if isinstance(skills, list) and skills:
            if isinstance(skills[0], dict):
                # Full canonical schema: [{name, confidence, sources}]
                skill_names = [s.get("name", "?") for s in skills[:10]]
            else:
                # Custom config: skills[].name → list of strings
                skill_names = [str(s) for s in skills[:10]]
            skill_str = c.wrap(c.blue, ", ".join(skill_names))
            if len(skills) > 10:
                skill_str += c.wrap(c.dim, f"  (+{len(skills) - 10} more)")
            lines.append(f"     {c.wrap(c.dim, 'skills:')} {skill_str}")

    # Experience (compact)
    exp = projected.get("experience")
    if exp and isinstance(exp, list) and exp and isinstance(exp[0], dict):
        for e in exp[:3]:
            company = e.get("company") or "?"
            title = e.get("title") or ""
            start = e.get("start") or "?"
            end = e.get("end") or "?"
            line = f"       {c.wrap(c.green, company)}"
            if title:
                line += f" — {c.wrap(c.white, title)}"
            line += f"  {c.wrap(c.dim, f'({start} → {end})')}"
            lines.append(line)
        if len(exp) > 3:
            lines.append(f"       {c.wrap(c.dim, f'... and {len(exp) - 3} more')}")

    # Education (compact)
    edu = projected.get("education")
    if edu and isinstance(edu, list) and edu and isinstance(edu[0], dict):
        for e in edu[:2]:
            inst = e.get("institution") or "?"
            degree = e.get("degree") or ""
            year = e.get("end_year") or ""
            line = f"       {c.wrap(c.green, inst)}"
            if degree:
                line += f" — {c.wrap(c.white, degree)}"
            if year:
                line += f"  {c.wrap(c.dim, f'({year})')}"
            lines.append(line)

    return "\n".join(lines)


def _render_summary(c: _Color, result: Any) -> str:
    lines: list[str] = []
    lines.append(c.wrap(c.cyan, "─" * 72))
    lines.append(c.wrap(c.bold, "  Pipeline summary"))
    lines.append(c.wrap(c.dim, "─" * 72))

    # Stats row
    stats = [
        ("bronze", str(result.bronze_count)),
        ("silver", str(result.silver_count)),
        ("gold", str(result.gold_count)),
        ("warnings", str(len(result.source_warnings))),
    ]
    stat_line = "  "
    for label, val in stats:
        color = c.yellow if label == "warnings" and int(val) > 0 else c.green
        stat_line += f"{c.wrap(c.dim, label)} {c.wrap(c.bold + color, val)}   "
    lines.append(stat_line.rstrip())

    # Confidence distribution
    if result.profiles:
        confs = [p.overall_confidence for p in result.profiles]
        high = sum(1 for x in confs if x >= 0.85)
        med = sum(1 for x in confs if 0.65 <= x < 0.85)
        low = sum(1 for x in confs if x < 0.65)
        dist = (
            f"  {c.wrap(c.dim, 'confidence dist:')}"
            f" {c.wrap(c.green, f'{high} high')}"
            f"  {c.wrap(c.yellow, f'{med} medium')}"
            f"  {c.wrap(c.red, f'{low} low')}"
        )
        lines.append(dist)

    # Source breakdown
    source_counts: dict[str, int] = {}
    for p in result.profiles:
        for sid in p.source_ids:
            src_type = sid.split(":")[0] if ":" in sid else sid.split("_")[0]
            source_counts[src_type] = source_counts.get(src_type, 0) + 1
    if source_counts:
        parts = [f"{c.wrap(c.blue, str(v))} {c.wrap(c.dim, k)}" for k, v in sorted(source_counts.items())]
        lines.append(f"  {c.wrap(c.dim, 'sources used:')} {'  '.join(parts)}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    _setup_logging(args.verbose)

    # Validate arg combinations
    if not any([args.csv, args.github_urls, args.resumes]):
        print("error: at least one of --csv / --github-urls / --resumes is required",
              file=sys.stderr)
        return 2

    if args.quiet and not args.output:
        print("error: --quiet requires --output (otherwise nothing would be produced)",
              file=sys.stderr)
        return 2

    # Color setup
    use_color = (not args.no_color) and sys.stdout.isatty()

    github_token = args.github_token or os.environ.get("GITHUB_TOKEN")

    inputs = PipelineInputs(
        recruiter_csv=args.csv,
        github_urls=args.github_urls,
        resume_paths=args.resumes,
        github_token=github_token,
    )

    pipeline = CandidateTransformerPipeline(inputs, config=None)
    config_display = "default (canonical schema)"
    if args.config:
        from .config import load_config
        try:
            pipeline.config = load_config(args.config)
            config_display = f"custom ({args.config})"
        except (FileNotFoundError, ValueError) as exc:
            print(f"error: bad config: {exc}", file=sys.stderr)
            return 2

    try:
        result = pipeline.run()
    except Exception as exc:  # noqa: BLE001
        from .projection import ProjectionError
        if isinstance(exc, ProjectionError):
            print(f"error: projection failed (on_missing=error policy): {exc}",
                  file=sys.stderr)
            return 3
        print(f"error: pipeline failed: {exc}", file=sys.stderr)
        return 1

    # Build the output JSON once
    output_json = json.dumps(
        result.projected, indent=args.indent, ensure_ascii=False, default=str
    )

    # --- Write to file ---
    if args.output and args.output != "-":
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_json + "\n", encoding="utf-8")

    # --- Stdout output ---
    if not args.quiet:
        if args.print_json or args.output == "-":
            # Full JSON to stdout
            print(output_json)
        elif args.summary:
            # Readable preview
            c = _Color(enabled=use_color)
            print(_render_banner(c, len(result.projected), config_display))
            print()
            profiles_to_show = result.profiles
            projected_to_show = result.projected
            if args.max_preview is not None and args.max_preview > 0:
                profiles_to_show = profiles_to_show[:args.max_preview]
                projected_to_show = projected_to_show[:args.max_preview]
            total = len(result.profiles)
            for i, (prof, proj) in enumerate(zip(profiles_to_show, projected_to_show), start=1):
                print(_render_profile_card(c, prof, proj, i, total))
                if i < len(profiles_to_show):
                    print()
            if args.max_preview is not None and total > args.max_preview:
                hidden = total - args.max_preview
                print()
                print(c.wrap(c.dim, f"  ... and {hidden} more (use --max-preview {total} to show all)"))
            print()
            print(_render_summary(c, result))

            # Warnings (if any, always show — not just in verbose)
            if result.source_warnings:
                print()
                print(c.wrap(c.yellow, "  ⚠  Warnings:"))
                for w in result.source_warnings[:10]:
                    print(f"     {c.wrap(c.dim, '•')} {w}")
                if len(result.source_warnings) > 10:
                    more = len(result.source_warnings) - 10
                    print(f"     {c.wrap(c.dim, f'... and {more} more (use -v to see all)')}")

            # File written notice
            if args.output and args.output != "-":
                print()
                print(c.wrap(c.dim, f"  → Full JSON written to {args.output}"))

    return 0


if __name__ == "__main__":
    sys.exit(main())
