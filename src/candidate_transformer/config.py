"""Runtime output-configuration schema + loader.

The pipeline engine produces a single canonical ``CandidateProfile``
per candidate. The *projection layer* then reshapes that profile into
whatever shape the caller asked for via a runtime config — without
touching engine code.

Supported config knobs
----------------------
* ``fields[]``        — select a subset of fields, optionally renaming
                        them (``from`` → ``path``) and applying a
                        per-field normalizer.
* ``include_confidence`` — toggle the ``overall_confidence`` field.
* ``include_provenance`` — toggle the ``provenance`` field.
* ``on_missing``      — what to do when a value is missing:
                          ``"null"``  → emit ``null``
                          ``"omit"``  → drop the field
                          ``"error"`` → raise ``ProjectionError``

If no config is supplied, the default config (matches the canonical
schema 1:1) is used.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


OnMissing = Literal["null", "omit", "error"]


class FieldSpec(BaseModel):
    """One field in the projected output.

    ``from`` is a dotted path into the canonical record (with ``[n]``
    indexing for lists / ``[].attr`` for element-wise projection).
    ``path`` is the key under which the value will appear in the
    output JSON.
    """

    model_config = ConfigDict(extra="forbid")

    path: str
    from_: str = Field(alias="from")
    type: str = "string"  # string | string[] | number | object | object[] | boolean
    required: bool = False
    normalize: str | None = None  # "E164" | "canonical" | "YYYY-MM" | None

    @field_validator("type")
    @classmethod
    def _validate_type(cls, v: str) -> str:
        allowed = {"string", "string[]", "number", "object", "object[]", "boolean"}
        if v not in allowed:
            raise ValueError(
                f"field type {v!r} not in {allowed}; "
                f"specify one of {sorted(allowed)}"
            )
        return v


class OutputConfig(BaseModel):
    """The full runtime output configuration."""

    model_config = ConfigDict(extra="forbid")

    fields: list[FieldSpec] = Field(default_factory=list)
    include_confidence: bool = True
    include_provenance: bool = True
    on_missing: OnMissing = "null"

    @field_validator("fields")
    @classmethod
    def _at_least_one_field(cls, v: list[FieldSpec]) -> list[FieldSpec]:
        if not v:
            raise ValueError(
                "config.fields must contain at least one field spec; "
                "use load_default_config() for the canonical schema"
            )
        return v


# ---------------------------------------------------------------------------
# Default config — matches the canonical schema 1:1
# ---------------------------------------------------------------------------

DEFAULT_FIELD_SPECS: list[dict[str, Any]] = [
    {"path": "candidate_id", "from": "candidate_id", "type": "string", "required": True},
    {"path": "full_name", "from": "full_name", "type": "string"},
    {"path": "emails", "from": "emails", "type": "string[]"},
    {"path": "phones", "from": "phones", "type": "string[]", "normalize": "E164"},
    {"path": "location", "from": "location", "type": "object"},
    {"path": "links", "from": "links", "type": "object"},
    {"path": "headline", "from": "headline", "type": "string"},
    {"path": "years_experience", "from": "years_experience", "type": "number"},
    {"path": "skills", "from": "skills", "type": "object[]"},
    {"path": "experience", "from": "experience", "type": "object[]"},
    {"path": "education", "from": "education", "type": "object[]"},
    {"path": "provenance", "from": "provenance", "type": "object[]"},
    {"path": "overall_confidence", "from": "overall_confidence", "type": "number"},
]


def default_config() -> OutputConfig:
    """Return a config that projects the full canonical schema unchanged."""
    return OutputConfig(
        fields=[FieldSpec(**spec) for spec in DEFAULT_FIELD_SPECS],
        include_confidence=True,
        include_provenance=True,
        on_missing="null",
    )


def load_config(path: str | Path | None) -> OutputConfig:
    """Load an ``OutputConfig`` from a JSON file.

    If ``path`` is ``None`` or the file does not exist, the default
    config is returned. This keeps the CLI usable without forcing the
    caller to pass ``--config``.
    """
    if path is None:
        return default_config()

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"config file not found: {p}")

    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"config file {p} is not valid JSON: {exc}") from exc

    return OutputConfig.model_validate(raw)
