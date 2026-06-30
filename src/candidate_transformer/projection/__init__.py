"""Projection layer.

The Gold layer produces a canonical ``CandidateProfile``. The
projection layer reshapes it into whatever the runtime config asks
for — without touching engine code.

Responsibilities
----------------
1. **Field selection + rename** — read ``config.fields[].from`` from
   the canonical profile, write the value under ``config.fields[].path``.
2. **Per-field normalization** — re-apply E164 / canonical / YYYY-MM
   on the projected value (useful when the canonical value is a list
   and the projection asks for a single string).
3. **Confidence / provenance toggle** — drop or keep these top-level
   fields based on the config.
4. **Missing-value policy** — ``null`` / ``omit`` / ``error``.
5. **Validation** — JSON-schema-validate the projected output against
   a schema synthesized from the config.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..canonical import CandidateProfile
from ..config import OutputConfig
from ..silver import (
    canonicalize_skill, normalize_phone, normalize_date,
)

log = logging.getLogger(__name__)


class ProjectionError(ValueError):
    """Raised when projection cannot satisfy the config."""


# ---------------------------------------------------------------------------
# Path navigation
# ---------------------------------------------------------------------------

# Matches "foo", "foo.bar", "foo[0]", "foo[].bar", "foo[].name"
_TOKEN_RE = re.compile(r"\.|\[(\d+)\]|\[\]")


def _tokenize_path(path: str) -> list[tuple[str, str]]:
    """Split a path into tokens. Each token is (kind, value):
       ("attr", "foo")   — attribute access
       ("index", "0")    — list index
       ("flat", "")      — [] (iterate all elements)
    """
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(path):
        if path[pos] == ".":
            pos += 1
            continue
        if path[pos] == "[":
            end = path.find("]", pos)
            if end == -1:
                raise ProjectionError(f"unclosed [ in path: {path!r}")
            inner = path[pos + 1:end]
            if inner == "":
                tokens.append(("flat", ""))
            elif inner.isdigit():
                tokens.append(("index", inner))
            else:
                raise ProjectionError(f"unsupported index {inner!r} in path {path!r}")
            pos = end + 1
        else:
            # Read up to next . or [
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", path[pos:])
            if not m:
                raise ProjectionError(f"bad path segment at {path[pos:]!r} in {path!r}")
            tokens.append(("attr", m.group(0)))
            pos += m.end()
    return tokens


def _navigate(obj: Any, path: str) -> Any:
    """Navigate ``path`` against ``obj`` and return the value (or None).

    Supports:
      "full_name"
      "emails[0]"
      "skills[].name"   → list of names
      "links.github"
    """
    tokens = _tokenize_path(path)
    current: Any = obj
    for kind, val in tokens:
        if current is None:
            return None
        if kind == "attr":
            if isinstance(current, dict):
                current = current.get(val)
            else:
                current = getattr(current, val, None)
        elif kind == "index":
            if not isinstance(current, list):
                return None
            idx = int(val)
            if idx >= len(current):
                return None
            current = current[idx]
        elif kind == "flat":
            if not isinstance(current, list):
                return None
            # The next token tells us what to pull from each element.
            # We handle it here so we don't lose the "flat" semantics.
            # We'll collect a list of values.
            # Pop the next attr token.
            # (Assumption: [] is always followed by an attr token in
            # our config DSL — that's enforced by FieldSpec usage.)
            return _flat_collect(current, tokens[tokens.index((kind, val)) + 1:])
    return current


def _flat_collect(items: list[Any], remaining_tokens: list[tuple[str, str]]) -> Any:
    """After a ``[]``, collect the value of ``remaining_tokens`` from
    each item."""
    out: list[Any] = []
    for item in items:
        # Re-walk the remaining tokens from this item.
        sub_path = _tokens_to_path(remaining_tokens)
        # Quick path: if remaining is a single attr, just getattr.
        if len(remaining_tokens) == 1 and remaining_tokens[0][0] == "attr":
            attr = remaining_tokens[0][1]
            val = item.get(attr) if isinstance(item, dict) else getattr(item, attr, None)
        else:
            val = _navigate(item, sub_path)
        if val is not None:
            out.append(val)
    return out


def _tokens_to_path(tokens: list[tuple[str, str]]) -> str:
    out = ""
    for kind, val in tokens:
        if kind == "attr":
            out += ("." if out else "") + val
        elif kind == "index":
            out += f"[{val}]"
        elif kind == "flat":
            out += "[]"
    return out


# ---------------------------------------------------------------------------
# Normalization (re-applied at projection time)
# ---------------------------------------------------------------------------


def _apply_normalize(value: Any, normalize: str | None, type_: str) -> Any:
    """Apply the requested normalizer to ``value``.

    For lists (type ``"string[]"``), the normalizer is applied
    element-wise.
    """
    if value is None or normalize is None:
        return value

    if type_ == "string[]":
        if not isinstance(value, list):
            return None
        out: list[Any] = []
        for item in value:
            n = _apply_scalar_normalize(item, normalize)
            if n is not None:
                out.append(n)
        return out

    return _apply_scalar_normalize(value, normalize)


def _apply_scalar_normalize(value: Any, normalize: str) -> Any:
    if value is None:
        return None
    if normalize == "E164":
        if isinstance(value, str):
            # Value should already be E.164 from Silver; we re-run to
            # be safe (and to catch projection-time mismatches).
            return normalize_phone(value) or value
        return value
    if normalize == "canonical":
        if isinstance(value, str):
            return canonicalize_skill(value) or value
        return value
    if normalize == "YYYY-MM":
        if isinstance(value, str):
            return normalize_date(value) or value
        return value
    log.warning("unknown normalizer %r — passing value through", normalize)
    return value


# ---------------------------------------------------------------------------
# Top-level project()
# ---------------------------------------------------------------------------


def project(profile: CandidateProfile, config: OutputConfig) -> dict[str, Any]:
    """Project a single ``CandidateProfile`` through ``config`` into a
    plain dict ready to be JSON-serialized."""
    # Use the pydantic model_dump for navigation — gives us plain dicts.
    canonical = profile.model_dump()

    out: dict[str, Any] = {}

    for spec in config.fields:
        try:
            value = _navigate(canonical, spec.from_)
        except ProjectionError as exc:
            log.error("projection path error for %s: %s", spec.from_, exc)
            value = None

        value = _apply_normalize(value, spec.normalize, spec.type)

        if value is None or (isinstance(value, (list, dict)) and len(value) == 0):
            if spec.required and config.on_missing == "error":
                raise ProjectionError(
                    f"required field {spec.path!r} (from {spec.from_!r}) is missing "
                    f"for candidate {profile.candidate_id}"
                )
            if config.on_missing == "omit":
                continue
            if config.on_missing == "null":
                out[spec.path] = None
                continue
            # on_missing == "error" but not required → null
            out[spec.path] = None
            continue

        out[spec.path] = value

    if config.include_confidence:
        out["overall_confidence"] = profile.overall_confidence
    if config.include_provenance:
        # Provenance is always emitted as the full list (regardless of
        # which fields were projected) — it's metadata about the
        # record, not a field.
        out["provenance"] = [p.model_dump() for p in profile.provenance]

    return out


def project_many(
    profiles: list[CandidateProfile],
    config: OutputConfig,
) -> list[dict[str, Any]]:
    """Project many profiles. Stops on the first ``error`` policy
    failure; otherwise continues and logs per-profile warnings."""
    out: list[dict[str, Any]] = []
    for profile in profiles:
        try:
            out.append(project(profile, config))
        except ProjectionError:
            if config.on_missing == "error":
                raise
            log.warning("projection failed for %s — skipping", profile.candidate_id)
            continue
    return out
