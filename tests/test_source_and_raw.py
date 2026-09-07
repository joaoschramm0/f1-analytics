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
