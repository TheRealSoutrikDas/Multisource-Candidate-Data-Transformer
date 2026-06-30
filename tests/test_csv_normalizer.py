"""Tests for the Recruiter CSV silver normalizer."""
from candidate_transformer.bronze import BronzeRecord
from candidate_transformer.silver.csv_normalizer import normalize_csv_record


def _bronze(location: str | None) -> BronzeRecord:
    return BronzeRecord(
        source="recruiter_csv",
        source_id="row-1",
        raw={
            "name": "Aarav Sharma",
            "email": "aarav@example.com",
            "phone": None,
            "current_company": None,
            "title": None,
            "location": location,
            "linkedin": None,
            "github": None,
        },
    )


class TestLocationParsing:
    def test_single_token_is_city_only(self):
        record = normalize_csv_record(_bronze("Bangalore"))
        assert record.location.city == "Bangalore"
        assert record.location.region is None
        assert record.location.country is None

    def test_city_and_recognized_country_two_parts(self):
        # Regression test: region used to incorrectly duplicate the
        # country value here instead of staying None.
        record = normalize_csv_record(_bronze("Bangalore, India"))
        assert record.location.city == "Bangalore"
        assert record.location.region is None
        assert record.location.country == "IN"

    def test_city_and_unrecognized_region_two_parts(self):
        # "Karnataka" isn't a country, so it should fall back to region
        # rather than being silently dropped or mistaken for a country.
        record = normalize_csv_record(_bronze("Bangalore, Karnataka"))
        assert record.location.city == "Bangalore"
        assert record.location.region == "Karnataka"
        assert record.location.country is None

    def test_city_region_country_three_parts(self):
        record = normalize_csv_record(_bronze("Bangalore, Karnataka, India"))
        assert record.location.city == "Bangalore"
        assert record.location.region == "Karnataka"
        assert record.location.country == "IN"

    def test_no_location(self):
        record = normalize_csv_record(_bronze(None))
        assert record.location is None
