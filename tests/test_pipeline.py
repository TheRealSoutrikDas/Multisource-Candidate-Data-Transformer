"""End-to-end pipeline tests (no network — uses local fixtures only)."""
import json
from pathlib import Path

import pytest

from candidate_transformer.pipeline import (
    CandidateTransformerPipeline, PipelineInputs,
)
from candidate_transformer.config import default_config


SAMPLES = Path(__file__).resolve().parents[1] / "data" / "sample_inputs"


@pytest.fixture
def pipeline_inputs():
    return PipelineInputs(
        recruiter_csv=SAMPLES / "recruiter.csv",
        # Skip GitHub to keep the test network-independent.
        github_urls=None,
        resume_paths=SAMPLES / "resumes",
    )


class TestPipelineEndToEnd:
    def test_runs_and_produces_profiles(self, pipeline_inputs):
        result = CandidateTransformerPipeline(pipeline_inputs).run()
        assert result.bronze_count > 0
        assert result.silver_count > 0
        assert result.gold_count > 0
        assert len(result.projected) == result.gold_count

    def test_merges_csv_and_resume_for_aarav(self, pipeline_inputs):
        result = CandidateTransformerPipeline(pipeline_inputs).run()
        aarav = next(
            p for p in result.profiles
            if p.full_name == "Aarav Sharma"
        )
        # Merged from CSV (twice — duplicate row) and resume.
        assert "csv_row_1" in aarav.source_ids
        assert "resume:aarav_sharma" in aarav.source_ids
        # Skills came from the resume.
        skill_names = {s.name for s in aarav.skills}
        assert "Python" in skill_names
        assert "Go" in skill_names

    def test_phone_normalized_to_e164(self, pipeline_inputs):
        result = CandidateTransformerPipeline(pipeline_inputs).run()
        for prof in result.profiles:
            for phone in prof.phones:
                assert phone.startswith("+")
                assert phone[1:].isdigit()

    def test_invalid_row_kept_with_empty_fields(self, pipeline_inputs):
        result = CandidateTransformerPipeline(pipeline_inputs).run()
        invalid = next(
            p for p in result.profiles
            if p.full_name == "Invalid Row"
        )
        assert invalid.emails == []
        assert invalid.phones == []
        assert invalid.skills == []

    def test_resume_only_candidate_present(self, pipeline_inputs):
        result = CandidateTransformerPipeline(pipeline_inputs).run()
        wei = next(
            (p for p in result.profiles if p.full_name == "Wei Chen"),
            None,
        )
        assert wei is not None
        assert "resume:wei_chen" in wei.source_ids

    def test_default_config_validates(self, pipeline_inputs):
        """All projected outputs must pass schema validation."""
        result = CandidateTransformerPipeline(
            pipeline_inputs, config=default_config()
        ).run()
        # If validation failed, the pipeline logs a warning. Check warnings.
        validation_warnings = [
            w for w in result.source_warnings if "validation" in w.lower()
        ]
        assert not validation_warnings, (
            f"validation warnings: {validation_warnings}"
        )

    def test_deterministic(self, pipeline_inputs):
        """Same inputs must produce same outputs across runs."""
        r1 = CandidateTransformerPipeline(pipeline_inputs).run()
        r2 = CandidateTransformerPipeline(pipeline_inputs).run()
        assert json.dumps(r1.projected, sort_keys=True, default=str) == \
               json.dumps(r2.projected, sort_keys=True, default=str)
