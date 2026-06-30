"""Tests for the projection layer."""
import pytest

from candidate_transformer.canonical import (
    CandidateProfile, Provenance, Skill, Experience, Links,
)
from candidate_transformer.config import OutputConfig, FieldSpec, default_config, load_config
from candidate_transformer.projection import project, ProjectionError
from candidate_transformer.projection.validator import build_schema, validate_one, ValidationError


def _make_profile() -> CandidateProfile:
    return CandidateProfile(
        candidate_id="cand:aarav.sharma@example.com",
        full_name="Aarav Sharma",
        emails=["aarav.sharma@example.com", "personal@example.com"],
        phones=["+919876543210"],
        headline="Senior Software Engineer",
        years_experience=7,
        skills=[
            Skill(name="Python", confidence=1.0, sources=["resume_file"]),
            Skill(name="Go", confidence=1.0, sources=["resume_file"]),
        ],
        experience=[
            Experience(company="Google", title="Senior Software Engineer",
                       start="2021-03", end="present", summary=None),
        ],
        links=Links(github="https://github.com/aaravsharma",
                    linkedin="https://www.linkedin.com/in/aaravsharma"),
        source_ids=["csv_1", "resume:aarav_sharma"],
        provenance=[
            Provenance(field="full_name", source="recruiter_csv",
                       method="csv_row", confidence=0.9, raw_value="Aarav Sharma"),
        ],
        overall_confidence=0.95,
    )


class TestProjectionPaths:
    def test_scalar_path(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="name", **{"from": "full_name", "type": "string"})],
            include_confidence=False,
            include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out == {"name": "Aarav Sharma"}

    def test_index_path_emails_0(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="primary_email", **{"from": "emails[0]", "type": "string"})],
            include_confidence=False, include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out == {"primary_email": "aarav.sharma@example.com"}

    def test_flat_path_skills_name(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="skills", **{"from": "skills[].name", "type": "string[]"})],
            include_confidence=False, include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out == {"skills": ["Python", "Go"]}

    def test_nested_object_path_links_github(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="github", **{"from": "links.github", "type": "string"})],
            include_confidence=False, include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out == {"github": "https://github.com/aaravsharma"}


class TestProjectionMissingPolicy:
    def test_null_policy_emits_null(self):
        # Profile with no phones.
        p = _make_profile()
        p.phones = []
        cfg = OutputConfig(
            fields=[FieldSpec(path="phone", **{"from": "phones[0]", "type": "string"})],
            include_confidence=False, include_provenance=False,
            on_missing="null",
        )
        out = project(p, cfg)
        assert out == {"phone": None}

    def test_omit_policy_drops_field(self):
        p = _make_profile()
        p.phones = []
        cfg = OutputConfig(
            fields=[FieldSpec(path="phone", **{"from": "phones[0]", "type": "string"})],
            include_confidence=False, include_provenance=False,
            on_missing="omit",
        )
        out = project(p, cfg)
        assert out == {}

    def test_error_policy_raises_for_required(self):
        p = _make_profile()
        p.phones = []
        cfg = OutputConfig(
            fields=[FieldSpec(path="phone", **{"from": "phones[0]", "type": "string", "required": True})],
            include_confidence=False, include_provenance=False,
            on_missing="error",
        )
        with pytest.raises(ProjectionError):
            project(p, cfg)

    def test_error_policy_null_for_non_required(self):
        # on_missing=error but field not required → null (no raise).
        p = _make_profile()
        p.phones = []
        cfg = OutputConfig(
            fields=[FieldSpec(path="phone", **{"from": "phones[0]", "type": "string"})],
            include_confidence=False, include_provenance=False,
            on_missing="error",
        )
        out = project(p, cfg)
        assert out == {"phone": None}


class TestProjectionNormalization:
    def test_e164_normalization_pass_through(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="phone", **{"from": "phones[0]", "type": "string", "normalize": "E164"})],
            include_confidence=False, include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out["phone"] == "+919876543210"

    def test_canonical_normalization_on_skills(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="skills", **{"from": "skills[].name", "type": "string[]", "normalize": "canonical"})],
            include_confidence=False, include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        # Skills were already canonicalized in Silver; projector passes them through.
        assert out["skills"] == ["Python", "Go"]


class TestProjectionToggles:
    def test_include_confidence(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="name", **{"from": "full_name", "type": "string"})],
            include_confidence=True,
            include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert out["overall_confidence"] == 0.95

    def test_exclude_confidence(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="name", **{"from": "full_name", "type": "string"})],
            include_confidence=False,
            include_provenance=False,
        )
        out = project(_make_profile(), cfg)
        assert "overall_confidence" not in out

    def test_include_provenance(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="name", **{"from": "full_name", "type": "string"})],
            include_confidence=False,
            include_provenance=True,
        )
        out = project(_make_profile(), cfg)
        assert "provenance" in out
        assert isinstance(out["provenance"], list)


class TestValidation:
    def test_validates_valid_output(self):
        cfg = default_config()
        p = _make_profile()
        out = project(p, cfg)
        # Should not raise.
        validate_one(out, cfg)

    def test_validation_catches_type_mismatch(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="age", **{"from": "years_experience", "type": "string"})],
            include_confidence=False, include_provenance=False,
        )
        # years_experience is a number, config says string.
        out = {"age": 7}  # int, not string
        with pytest.raises(ValidationError):
            validate_one(out, cfg)

    def test_validation_catches_missing_required(self):
        cfg = OutputConfig(
            fields=[FieldSpec(path="name", **{"from": "full_name", "type": "string", "required": True})],
            include_confidence=False, include_provenance=False,
        )
        with pytest.raises(ValidationError):
            validate_one({}, cfg)


class TestConfigLoading:
    def test_default_config_loads(self):
        cfg = default_config()
        assert len(cfg.fields) >= 10
        assert cfg.include_confidence is True
        assert cfg.include_provenance is True

    def test_load_config_from_file(self, tmp_path):
        p = tmp_path / "cfg.json"
        p.write_text('{"fields": [{"path": "name", "from": "full_name", "type": "string"}], "include_confidence": false, "include_provenance": false}')
        cfg = load_config(p)
        assert len(cfg.fields) == 1
        assert cfg.fields[0].path == "name"

    def test_load_config_rejects_invalid_json(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text("{not valid json")
        with pytest.raises(ValueError):
            load_config(p)

    def test_load_config_rejects_empty_fields(self, tmp_path):
        p = tmp_path / "empty.json"
        p.write_text('{"fields": [], "include_confidence": true}')
        with pytest.raises(ValueError):
            load_config(p)
