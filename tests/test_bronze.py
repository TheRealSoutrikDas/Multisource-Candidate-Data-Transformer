"""Tests for Bronze-layer robustness.

These tests exercise the "robust" requirement: garbage inputs must
not crash the ingester; they must be skipped with a warning.
"""
import pytest
from pathlib import Path

from candidate_transformer.bronze.csv_source import RecruiterCSVIngester
from candidate_transformer.bronze.github_source import GitHubIngester, parse_github_login
from candidate_transformer.bronze.resume_source import ResumeIngester
from candidate_transformer.bronze import BronzeRecord


class TestRecruiterCSVIngester:
    def test_normal_csv(self, tmp_path):
        csv = tmp_path / "r.csv"
        csv.write_text(
            "name,email,phone,current_company,title\n"
            "Alice,alice@example.com,+14155551234,Acme,Engineer\n"
        )
        recs = RecruiterCSVIngester(csv).ingest()
        assert len(recs) == 1
        assert recs[0].raw["name"] == "Alice"

    def test_semicolon_delimited(self, tmp_path):
        csv = tmp_path / "r.csv"
        csv.write_text(
            "name;email\nAlice;alice@example.com\n"
        )
        recs = RecruiterCSVIngester(csv).ingest()
        assert len(recs) == 1
        assert recs[0].raw["email"] == "alice@example.com"

    def test_missing_file(self, tmp_path):
        # Should not raise — should return [].
        recs = RecruiterCSVIngester(tmp_path / "nonexistent.csv").ingest()
        assert recs == []

    def test_skips_rows_without_name_and_email(self, tmp_path):
        csv = tmp_path / "r.csv"
        csv.write_text(
            "name,email\n"
            ",\n"  # empty row
            "Alice,alice@example.com\n"
            ",\n"
        )
        recs = RecruiterCSVIngester(csv).ingest()
        assert len(recs) == 1

    def test_tolerates_extra_columns(self, tmp_path):
        csv = tmp_path / "r.csv"
        csv.write_text(
            "name,email,extra_col\n"
            "Alice,alice@example.com,foo\n"
        )
        recs = RecruiterCSVIngester(csv).ingest()
        assert len(recs) == 1

    def test_header_aliases(self, tmp_path):
        csv = tmp_path / "r.csv"
        csv.write_text(
            "Full Name,Email Address,Mobile\n"
            "Alice,alice@example.com,+14155551234\n"
        )
        recs = RecruiterCSVIngester(csv).ingest()
        assert len(recs) == 1
        assert recs[0].raw["name"] == "Alice"
        assert recs[0].raw["email"] == "alice@example.com"
        assert recs[0].raw["phone"] == "+14155551234"


class TestGitHubURLParsing:
    @pytest.mark.parametrize("url,expected", [
        ("https://github.com/torvalds", "torvalds"),
        ("https://www.github.com/torvalds", "torvalds"),
        ("https://github.com/torvalds/", "torvalds"),
        ("https://github.com/torvalds?tab=repositories", "torvalds"),
        ("https://github.com/torvalds#README", "torvalds"),
        ("github.com/yyx990803", "yyx990803"),
        ("http://github.com/yyx990803/", "yyx990803"),
        ("https://github.com/orgs/python", None),  # 'orgs' filtered out
        ("https://example.com/foo", None),
        ("", None),
        (None, None),
        ("not a url", None),
    ])
    def test_parse_login(self, url, expected):
        assert parse_github_login(url) == expected


class TestResumeIngester:
    def test_pdf_extraction(self):
        # Use the sample resume shipped with the repo.
        path = Path(__file__).resolve().parents[1] / "data" / "sample_inputs" / "resumes" / "wei_chen.pdf"
        if not path.exists():
            pytest.skip("sample PDF not present")
        recs = ResumeIngester(path).ingest()
        assert len(recs) == 1
        assert "wei.chen@example.com" in recs[0].raw["text"]

    def test_docx_extraction(self):
        path = Path(__file__).resolve().parents[1] / "data" / "sample_inputs" / "resumes" / "aarav_sharma.docx"
        if not path.exists():
            pytest.skip("sample DOCX not present")
        recs = ResumeIngester(path).ingest()
        assert len(recs) == 1
        assert "Aarav Sharma" in recs[0].raw["text"]

    def test_directory_expansion(self):
        path = Path(__file__).resolve().parents[1] / "data" / "sample_inputs" / "resumes"
        if not path.exists():
            pytest.skip("resumes dir not present")
        recs = ResumeIngester(path).ingest()
        assert len(recs) >= 3  # at least 3 sample resumes

    def test_unsupported_extension_skipped(self, tmp_path):
        bad = tmp_path / "foo.xyz"
        bad.write_text("hello")
        recs = ResumeIngester(bad).ingest()
        assert recs == []

    def test_nonexistent_file_skipped(self, tmp_path):
        recs = ResumeIngester(tmp_path / "nope.pdf").ingest()
        assert recs == []

    def test_corrupted_pdf_does_not_crash(self, tmp_path):
        """A corrupted PDF should not crash the ingester.

        With the new two-column-aware extractor, a corrupted PDF
        produces a record with empty text (rather than being silently
        skipped). This is the "honestly empty" behavior — the Silver
        normalizer will produce a profile with all-null fields, which
        is preferable to silently dropping the file.
        """
        bad = tmp_path / "broken.pdf"
        bad.write_bytes(b"not really a pdf")
        recs = ResumeIngester(bad).ingest()
        # Either 0 records (old behavior) or 1 record with empty text
        # (new behavior) — both are acceptable as long as it doesn't crash.
        assert len(recs) <= 1
        if recs:
            assert recs[0].raw["text"] == ""
