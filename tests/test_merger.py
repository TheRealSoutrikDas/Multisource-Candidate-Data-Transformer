"""Tests for the Gold layer (matcher + merger + confidence)."""
import pytest

from candidate_transformer.canonical import (
    Experience, Location, Links, Provenance, Skill, SourceRecord,
)
from candidate_transformer.gold.matcher import cluster_records
from candidate_transformer.gold.merger import merge_cluster, _make_candidate_id
from candidate_transformer.gold.confidence import compute_overall_confidence
from candidate_transformer.canonical import CandidateProfile


def _make_rec(
    source: str,
    source_id: str,
    *,
    full_name: str | None = None,
    emails: list[str] | None = None,
    phones: list[str] | None = None,
    skills: list[Skill] | None = None,
    headline: str | None = None,
    experience: list[Experience] | None = None,
    links: Links | None = None,
    confidence: float = 0.8,
) -> SourceRecord:
    return SourceRecord(
        source=source,
        source_id=source_id,
        candidate_id_hint=(emails[0] if emails else None),
        full_name=full_name,
        emails=emails or [],
        phones=phones or [],
        location=None,
        links=links or Links(),
        headline=headline,
        years_experience=None,
        skills=skills or [],
        experience=experience or [],
        education=[],
        provenance=[],
        confidence=confidence,
    )


class TestMatcher:
    def test_clusters_by_email(self):
        r1 = _make_rec("recruiter_csv", "csv_1", emails=["a@b.com"])
        r2 = _make_rec("resume_file", "res_1", emails=["a@b.com"])
        clusters = cluster_records([r1, r2])
        assert len(clusters) == 1
        assert len(clusters[0]) == 2

    def test_clusters_by_phone(self):
        r1 = _make_rec("recruiter_csv", "csv_1", phones=["+14155551234"])
        r2 = _make_rec("resume_file", "res_1", phones=["+14155551234"])
        clusters = cluster_records([r1, r2])
        assert len(clusters) == 1

    def test_clusters_by_github_login(self):
        r1 = _make_rec("github_api", "gh_1", links=Links(github="https://github.com/torvalds"))
        r2 = _make_rec("resume_file", "res_1", links=Links(github="https://github.com/torvalds"))
        clusters = cluster_records([r1, r2])
        assert len(clusters) == 1

    def test_does_not_merge_unrelated(self):
        r1 = _make_rec("recruiter_csv", "csv_1", emails=["a@b.com"], full_name="Alice")
        r2 = _make_rec("recruiter_csv", "csv_2", emails=["c@d.com"], full_name="Charlie")
        clusters = cluster_records([r1, r2])
        assert len(clusters) == 2

    def test_empty_input(self):
        assert cluster_records([]) == []


class TestMerger:
    def test_picks_csv_name_over_resume_when_both_present(self):
        csv_rec = _make_rec("recruiter_csv", "csv_1", full_name="Alice CSV", emails=["a@b.com"])
        resume_rec = _make_rec("resume_file", "res_1", full_name="Alice Resume", emails=["a@b.com"])
        profile = merge_cluster([csv_rec, resume_rec])
        # CSV is higher priority than resume.
        assert profile.full_name == "Alice CSV"

    def test_unions_emails(self):
        csv_rec = _make_rec("recruiter_csv", "csv_1", emails=["a@b.com"])
        resume_rec = _make_rec("resume_file", "res_1", emails=["a@b.com", "x@y.com"])
        profile = merge_cluster([csv_rec, resume_rec])
        assert set(profile.emails) == {"a@b.com", "x@y.com"}

    def test_unions_skills_and_bumps_confidence_on_agreement(self):
        csv_skills = [Skill(name="Python", confidence=1.0, sources=["recruiter_csv"])]
        resume_skills = [Skill(name="Python", confidence=1.0, sources=["resume_file"]),
                         Skill(name="Go", confidence=1.0, sources=["resume_file"])]
        csv_rec = _make_rec("recruiter_csv", "csv_1", emails=["a@b.com"], skills=csv_skills)
        resume_rec = _make_rec("resume_file", "res_1", emails=["a@b.com"], skills=resume_skills)
        profile = merge_cluster([csv_rec, resume_rec])
        skill_names = {s.name for s in profile.skills}
        assert skill_names == {"Python", "Go"}
        # Python was reported by 2 sources — confidence should bump above 1.0 (capped).
        py = next(s for s in profile.skills if s.name == "Python")
        assert py.confidence == 1.0
        assert set(py.sources) == {"recruiter_csv", "resume_file"}

    def test_candidate_id_prefers_email(self):
        rec = _make_rec("recruiter_csv", "csv_1", emails=["a@b.com"], full_name="Alice")
        assert _make_candidate_id([rec]) == "cand:a@b.com"

    def test_candidate_id_falls_back_to_phone(self):
        rec = _make_rec("recruiter_csv", "csv_1", phones=["+14155551234"], full_name="Alice")
        assert _make_candidate_id([rec]) == "cand:+14155551234"

    def test_candidate_id_falls_back_to_github_login(self):
        rec = _make_rec("github_api", "gh_1", links=Links(github="https://github.com/torvalds"))
        assert _make_candidate_id([rec]) == "cand:github:torvalds"

    def test_candidate_id_falls_back_to_hash(self):
        rec = _make_rec("recruiter_csv", "csv_1", full_name="Mystery Person")
        cid = _make_candidate_id([rec])
        assert cid.startswith("cand:cluster:")

    def test_merge_empty_cluster_raises(self):
        with pytest.raises(ValueError):
            merge_cluster([])


class TestConfidence:
    def test_high_confidence_for_rich_profile(self):
        p = CandidateProfile(
            candidate_id="cand:a@b.com",
            full_name="Alice",
            emails=["a@b.com"],
            phones=["+14155551234"],
            skills=[Skill(name="Python", confidence=1.0, sources=["recruiter_csv"])],
            experience=[Experience(company="Acme", title="SWE", start="2020-01", end="present")],
            source_ids=["csv_1", "res_1"],
            provenance=[Provenance(field="full_name", source="recruiter_csv", method="csv_row", confidence=0.9)],
        )
        score = compute_overall_confidence(p)
        assert 0.8 <= score <= 1.0

    def test_low_confidence_for_sparse_profile(self):
        p = CandidateProfile(
            candidate_id="cand:cluster:abc",
            full_name=None,
            emails=[],
            phones=[],
            source_ids=["csv_1"],
        )
        score = compute_overall_confidence(p)
        assert score <= 0.6
