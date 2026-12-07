from f1_analytics.pipeline import is_official_grand_prix, session_endpoint_names
from f1_analytics.raw_store import source_key
from f1_analytics.source import OpenF1Client


def test_comparison_query_matches_openf1_syntax():
    url = OpenF1Client.build_url("https://api.openf1.org/v1", "car_data", {"speed>=": 315})
    assert url.endswith("speed%3E=315")
    assert "%3E%3D" not in url


def test_source_keys_are_scoped_to_the_endpoint_context():
    assert source_key("laps", {"session_key": 10, "driver_number": 12, "lap_number": 3}) == {
        "session_key": 10,
        "driver_number": 12,
        "lap_number": 3,
    }
    assert source_key(
        "car_data", {"session_key": 10, "driver_number": 12, "date": "2025-01-01"}
    ) == {
        "session_key": 10,
        "driver_number": 12,
        "date": "2025-01-01",
    }


def test_circuit_info_supports_camel_case_source_fields():
    assert source_key("circuit_info", {"circuitKey": 61, "year": 2023}) == {
        "circuit_key": 61,
        "year": 2023,
    }


def test_season_scope_excludes_tests_and_cancelled_meetings():
    assert is_official_grand_prix({"meeting_name": "Australian Grand Prix"})
    assert not is_official_grand_prix({"meeting_name": "Pre-Season Testing"})
    assert not is_official_grand_prix({"meeting_name": "Bahrain Grand Prix", "is_cancelled": True})


def test_starting_grid_is_requested_with_qualifying_not_race_session():
    assert "starting_grid" in session_endpoint_names("Qualifying")
    assert "starting_grid" in session_endpoint_names("Sprint Qualifying")
    assert "starting_grid" not in session_endpoint_names("Race")
    assert "position" in session_endpoint_names("Race")
