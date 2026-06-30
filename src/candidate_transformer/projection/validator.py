"""Output validation.

Synthesizes a JSON Schema from an ``OutputConfig`` and validates the
projected output against it. This is the last gate before the
pipeline returns JSON to the caller — if validation fails, we raise
``ValidationError`` rather than emit invalid output.

The schema is intentionally permissive about extra fields (the
projector only emits what the config asks for) but strict about types
and required-ness.
"""

from __future__ import annotations

import logging
from typing import Any

import jsonschema
from jsonschema import Draft7Validator

from ..config import OutputConfig

log = logging.getLogger(__name__)


class ValidationError(ValueError):
    """Raised when projected output fails JSON-schema validation."""


_TYPE_TO_JSONSCHEMA = {
    "string": "string",
    "string[]": "array",
    "number": "number",
    "object": "object",
    "object[]": "array",
    "boolean": "boolean",
}


def build_schema(config: OutputConfig) -> dict[str, Any]:
    """Synthesize a JSON Schema (draft-07) from the config."""
    properties: dict[str, Any] = {}
    required: list[str] = []

    for spec in config.fields:
        json_type = _TYPE_TO_JSONSCHEMA.get(spec.type)
        if json_type is None:
            # Unknown type — allow anything.
            properties[spec.path] = {}
        else:
            properties[spec.path] = {"type": [json_type, "null"]}
        if spec.required:
            required.append(spec.path)

    if config.include_confidence:
        properties["overall_confidence"] = {"type": ["number", "null"]}
    if config.include_provenance:
        properties["provenance"] = {"type": ["array", "null"]}

    schema: dict[str, Any] = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": properties,
        "additionalProperties": True,  # we don't forbid extras (forward-compat)
    }
    if required:
        schema["required"] = required
    return schema


def validate_one(doc: dict[str, Any], config: OutputConfig) -> None:
    """Validate a single projected document. Raises ``ValidationError``."""
    schema = build_schema(config)
    validator = Draft7Validator(schema)
    errors = sorted(validator.iter_errors(doc), key=lambda e: list(e.path))
    if errors:
        msgs = []
        for err in errors:
            path = ".".join(str(p) for p in err.path) or "<root>"
            msgs.append(f"  at {path}: {err.message}")
        raise ValidationError(
            "projected output failed schema validation:\n" + "\n".join(msgs)
        )


def validate_many(docs: list[dict[str, Any]], config: OutputConfig) -> None:
    """Validate a list of projected documents."""
    for i, doc in enumerate(docs):
        try:
            validate_one(doc, config)
        except ValidationError as exc:
            raise ValidationError(f"document #{i} failed validation:\n{exc}") from exc
