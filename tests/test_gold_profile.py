"""Gold-profile comparison test.

Defines a hand-written "expected" profile for one candidate (Aarav
Sharma) and asserts the pipeline output matches it on a set of
critical fields. This is the "gold profile" comparison the assignment
asks for — a deterministic, expert-validated reference.
"""
import json
from pathlib import Path

import pytest

from candidate_transformer.pipeline import CandidateTransformerPipeline, PipelineInputs


SAMPLES = Path(__file__).resolve().parents[1] / "data" / "sample_inputs"


# Hand-written expected profile for Aarav Sharma. The pipeline should
# match all of these exactly (deterministic).
EXPECTED_AARAV = {
    "candidate_id": "cand:aarav.sharma@example.com",
    "full_name": "Aarav Sharma",
    "emails": ["aarav.sharma@example.com"],
    "phones": ["+919876543210"],
    "headline": "Senior Software Engineer",
    "years_experience": 7,
    "links": {
        "linkedin": "https://www.linkedin.com/in/aaravsharma",
        "github": "https://github.com/aaravsharma",
        "portfolio": None,
        "other": [],
    },
    "skills_subset": {  # just check these are present (the full list is long)
        "Python", "Go", "JavaScript", "TypeScript", "React", "Django",
        "Amazon Web Services", "Docker", "Kubernetes", "PostgreSQL",
    },
    "experience_first": {
        "company": "Google",
        "title": "Senior Software Engineer",
        "start": "2021-03",
        "end": "present",
    },
    "education_first": {
        "institution": "Indian Institute of Technology",
        "degree": "B.Tech",
        "end_year": 2016,
    },
    "source_ids": ["csv_row_1", "csv_row_4", "resume:aarav_sharma"],
}


@pytest.fixture
def aarav_profile():
    inputs = PipelineInputs(
        recruiter_csv=SAMPLES / "recruiter.csv",
        resume_paths=SAMPLES / "resumes",
    )
    result = CandidateTransformerPipeline(inputs).run()
    return next(p for p in result.profiles if p.full_name == "Aarav Sharma")


class TestGoldProfile:
    def test_candidate_id(self, aarav_profile):
        assert aarav_profile.candidate_id == EXPECTED_AARAV["candidate_id"]

    def test_full_name(self, aarav_profile):
        assert aarav_profile.full_name == EXPECTED_AARAV["full_name"]

    def test_emails(self, aarav_profile):
        assert aarav_profile.emails == EXPECTED_AARAV["emails"]

    def test_phones_e164(self, aarav_profile):
        assert aarav_profile.phones == EXPECTED_AARAV["phones"]

    def test_headline(self, aarav_profile):
        assert aarav_profile.headline == EXPECTED_AARAV["headline"]

    def test_years_experience(self, aarav_profile):
        assert aarav_profile.years_experience == EXPECTED_AARAV["years_experience"]

    def test_links(self, aarav_profile):
        assert aarav_profile.links.linkedin == EXPECTED_AARAV["links"]["linkedin"]
        assert aarav_profile.links.github == EXPECTED_AARAV["links"]["github"]

    def test_skills_subset_present(self, aarav_profile):
        actual = {s.name for s in aarav_profile.skills}
        missing = EXPECTED_AARAV["skills_subset"] - actual
        assert not missing, f"missing skills: {missing}"

    def test_experience_first(self, aarav_profile):
        exp = aarav_profile.experience[0]
        assert (exp.company, exp.title, exp.start, exp.end) == (
            EXPECTED_AARAV["experience_first"]["company"],
            EXPECTED_AARAV["experience_first"]["title"],
            EXPECTED_AARAV["experience_first"]["start"],
            EXPECTED_AARAV["experience_first"]["end"],
        )

    def test_education_first(self, aarav_profile):
        edu = aarav_profile.education[0]
        assert (edu.institution, edu.degree, edu.end_year) == (
            EXPECTED_AARAV["education_first"]["institution"],
            EXPECTED_AARAV["education_first"]["degree"],
            EXPECTED_AARAV["education_first"]["end_year"],
        )

    def test_source_ids(self, aarav_profile):
        assert sorted(aarav_profile.source_ids) == sorted(EXPECTED_AARAV["source_ids"])

    def test_provenance_has_entries_for_populated_fields(self, aarav_profile):
        prov_fields = {p.field for p in aarav_profile.provenance}
        # Every populated top-level field should have provenance.
        if aarav_profile.full_name:
            assert "full_name" in prov_fields
        if aarav_profile.emails:
            assert "emails" in prov_fields
        if aarav_profile.phones:
            assert "phones" in prov_fields
        if aarav_profile.skills:
            assert "skills" in prov_fields
