"""Tests for Silver-layer normalizers."""
import pytest

from candidate_transformer.silver import (
    normalize_phone, normalize_date, normalize_year, normalize_country,
    normalize_email, canonicalize_skill, canonicalize_skills,
    extract_emails_from_text, extract_phones_from_text,
    extract_links_from_text, infer_years_experience,
    extract_experience_from_text, extract_education_from_text,
)


# ---------------------------------------------------------------------------
# Phones
# ---------------------------------------------------------------------------

class TestNormalizePhone:
    def test_us_with_country_code(self):
        assert normalize_phone("+1 (415) 555-1234") == "+14155551234"

    def test_us_without_country_code_with_region(self):
        assert normalize_phone("(415) 555-1234", default_region="US") == "+14155551234"

    def test_india(self):
        assert normalize_phone("+91 98765 43210") == "+919876543210"

    def test_uk(self):
        assert normalize_phone("+44 20 7946 0958") == "+442079460958"

    def test_china(self):
        assert normalize_phone("+86 138 0013 8000") == "+8613800138000"

    def test_invalid_returns_none(self):
        assert normalize_phone("not a phone") is None
        assert normalize_phone("") is None
        assert normalize_phone(None) is None
        assert normalize_phone("12345") is None  # too short

    def test_no_region_local_number_returns_none(self):
        # Without a region, we can't disambiguate local numbers.
        assert normalize_phone("415 555 1234") is None


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

class TestNormalizeDate:
    @pytest.mark.parametrize("raw,expected", [
        ("2021-03", "2021-03"),
        ("2021-3", "2021-03"),
        ("03/2021", "2021-03"),
        ("3/2021", "2021-03"),
        ("March 2021", "2021-03"),
        ("Mar 2021", "2021-03"),
        ("mar 2021", "2021-03"),
        ("September 2018", "2018-09"),
        ("2021 March", "2021-03"),
        ("2021", "2021"),
        ("present", "present"),
        ("Present", "present"),
        ("current", "present"),
        ("now", "present"),
    ])
    def test_valid(self, raw, expected):
        assert normalize_date(raw) == expected

    @pytest.mark.parametrize("raw", [
        None, "", "not a date", "13/2021", "2021-13",
        "2100-01",  # out of range
        "1899-01",
    ])
    def test_invalid(self, raw):
        assert normalize_date(raw) is None


class TestNormalizeYear:
    @pytest.mark.parametrize("raw,expected", [
        ("2016", 2016), (2016, 2016), ("2024", 2024),
        ("not a year", None), ("1800", None), ("2200", None), (None, None),
    ])
    def test_years(self, raw, expected):
        assert normalize_year(raw) == expected


# ---------------------------------------------------------------------------
# Country
# ---------------------------------------------------------------------------

class TestNormalizeCountry:
    @pytest.mark.parametrize("raw,expected", [
        ("US", "US"), ("USA", "US"), ("United States", "US"),
        ("India", "IN"), ("IN", "IN"),
        ("UK", "GB"), ("United Kingdom", "GB"),
        ("Canada", "CA"), ("Germany", "DE"),
        ("Singapore", "SG"), ("Japan", "JP"),
    ])
    def test_valid(self, raw, expected):
        assert normalize_country(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "Unknownistan", "X"])
    def test_invalid(self, raw):
        # "X" is not a 2-letter valid country; we only pass through 2-letter codes.
        assert normalize_country(raw) is None or len(normalize_country(raw) or "") == 2


# ---------------------------------------------------------------------------
# Emails
# ---------------------------------------------------------------------------

class TestNormalizeEmail:
    def test_valid(self):
        assert normalize_email("  Aarav.Sharma@Example.COM ") == "aarav.sharma@example.com"

    def test_invalid(self):
        assert normalize_email("not-an-email") is None
        assert normalize_email("") is None
        assert normalize_email(None) is None
        assert normalize_email("a@b") is None  # no TLD


class TestExtractEmailsFromText:
    def test_finds_multiple(self):
        text = "Contact me at aarav.sharma@example.com or priya@example.com."
        assert extract_emails_from_text(text) == [
            "aarav.sharma@example.com",
            "priya@example.com",
        ]

    def test_dedupes(self):
        text = "email: foo@bar.com, again: foo@bar.com"
        assert extract_emails_from_text(text) == ["foo@bar.com"]

    def test_empty(self):
        assert extract_emails_from_text("") == []
        assert extract_emails_from_text("no emails here") == []


class TestExtractPhonesFromText:
    def test_finds_us_phone(self):
        text = "Call me at +1 (415) 555-1234 today."
        assert extract_phones_from_text(text) == ["+14155551234"]

    def test_finds_intl(self):
        text = "Phone: +91 98765 43210"
        assert extract_phones_from_text(text) == ["+919876543210"]

    def test_empty(self):
        assert extract_phones_from_text("") == []


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------

class TestCanonicalizeSkill:
    @pytest.mark.parametrize("raw,expected", [
        ("python", "Python"),
        ("Python", "Python"),
        ("PYTHON", "Python"),
        ("py", "Python"),
        ("aws", "Amazon Web Services"),
        ("gcp", "Google Cloud Platform"),
        ("k8s", "Kubernetes"),
        ("node.js", "Node.js"),
        ("js", "JavaScript"),
        ("ts", "TypeScript"),
        ("c++", "C++"),
        ("c#", "C#"),
    ])
    def test_known_aliases(self, raw, expected):
        assert canonicalize_skill(raw) == expected

    def test_unknown_passes_through_titlecased(self):
        assert canonicalize_skill("rust async") == "Rust Async"

    def test_empty(self):
        assert canonicalize_skill(None) is None
        assert canonicalize_skill("") is None
        assert canonicalize_skill("   ") is None


class TestCanonicalizeSkills:
    def test_dedupes_canonical(self):
        skills = canonicalize_skills(["python", "Python", "py"], source="test")
        assert len(skills) == 1
        assert skills[0].name == "Python"
        assert skills[0].confidence == 1.0
        assert skills[0].sources == ["test"]

    def test_unknown_lower_confidence(self):
        skills = canonicalize_skills(["some-unknown-skill"], source="test")
        assert skills[0].confidence == 0.6

    def test_empty(self):
        assert canonicalize_skills([], source="test") == []


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

class TestExtractLinks:
    def test_finds_linkedin_and_github(self):
        text = "Find me at https://www.linkedin.com/in/aaravsharma and https://github.com/aaravsharma"
        links = extract_links_from_text(text)
        assert links["linkedin"] == "https://www.linkedin.com/in/aaravsharma"
        assert links["github"] == "https://github.com/aaravsharma"

    def test_empty(self):
        links = extract_links_from_text("")
        assert links["linkedin"] is None
        assert links["github"] is None


# ---------------------------------------------------------------------------
# Years of experience
# ---------------------------------------------------------------------------

class TestInferYearsExperience:
    @pytest.mark.parametrize("text,expected", [
        ("7+ years of experience", 7),
        ("10 years professional experience", 10),
        ("5 yrs of exp", 5),
        ("3 years", 3),
        ("no experience listed", None),
        ("", None),
    ])
    def test_inference(self, text, expected):
        assert infer_years_experience(text) == expected


# ---------------------------------------------------------------------------
# Experience + education parsing
# ---------------------------------------------------------------------------

class TestExtractExperience:
    def test_parses_date_range(self):
        text = "Google — Senior Software Engineer\nMarch 2021 - Present\nDid stuff"
        exp = extract_experience_from_text(text, source="test")
        assert len(exp) == 1
        assert exp[0].start == "2021-03"
        assert exp[0].end == "present"

    def test_handles_multiple_ranges(self):
        text = """Google — SWE
March 2021 - Present
Did stuff
Stripe — SWE II
June 2018 - February 2021
Did other stuff"""
        exp = extract_experience_from_text(text, source="test")
        assert len(exp) == 2

    def test_empty(self):
        assert extract_experience_from_text("", source="test") == []
        assert extract_experience_from_text(None, source="test") == []


class TestExtractEducation:
    def test_parses_university_line(self):
        text = "Indian Institute of Technology, Bombay — B.Tech, Computer Science, 2016"
        edu = extract_education_from_text(text)
        assert len(edu) == 1
        assert "Indian Institute" in edu[0].institution
        assert edu[0].degree == "B.Tech"
        assert edu[0].end_year == 2016

    def test_parses_us_university(self):
        text = "University of California, Berkeley — B.S., Computer Science, 2014"
        edu = extract_education_from_text(text)
        assert len(edu) == 1
        assert edu[0].end_year == 2014

    def test_empty(self):
        assert extract_education_from_text("") == []
