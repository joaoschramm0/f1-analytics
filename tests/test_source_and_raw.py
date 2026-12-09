from datetime import UTC, datetime

from f1_analytics.pipeline import (
    IngestionPipeline,
    RequestSpec,
    _RunState,
    is_official_grand_prix,
    session_endpoint_names,
)
from f1_analytics.raw_store import source_key
from f1_analytics.session_types import session_kind
from f1_analytics.source import FetchAttempt, FetchResult, OpenF1Client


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


def test_sprint_session_label_and_missing_grid():
    kind = session_kind({"session_type": "Race", "session_name": "Sprint"})
    assert kind == "sprint"
    assert "overtakes" in session_endpoint_names(kind)
    assert "championship_teams" not in session_endpoint_names(kind)
    assert (
        session_kind({"session_type": "Qualifying", "session_name": "Sprint Qualifying"})
        == "sprint qualifying"
    )
    state = _RunState(requested=1)
    missing = FetchResult(
        "starting_grid", "", None, (FetchAttempt(1, datetime.now(UTC), 0, 404, None, "HTTP 404"),)
    )
    assert (
        IngestionPipeline(None, None)._consume_result(
            RequestSpec("starting_grid", {}), missing, state, 0
        )
        == []
    )
    assert state.failed == 0


def test_openf1_client_requests_gzip_and_reuses_connection():
    import gzip
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    connections = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            connections.append((self.client_address[1], self.headers.get("Accept-Encoding")))
            response = gzip.compress(b'[{"sample": 1}]')
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            client = OpenF1Client(f"http://127.0.0.1:{server.server_port}")
            assert client.fetch("test").payload == [{"sample": 1}]
            assert client.fetch("test").payload == [{"sample": 1}]
        finally:
            server.shutdown()
            thread.join()
    assert connections[0] == connections[1]
    assert connections[0][1] == "gzip"


def test_circuit_map_404_is_recorded_without_failing_ingestion():
    from unittest.mock import Mock

    store = Mock()
    client = Mock()
    client.fetch.return_value = FetchResult(
        "circuit_info",
        "https://example.test/circuit",
        None,
        (FetchAttempt(1, datetime.now(UTC), 0, 404, None, "HTTP 404"),),
    )
    summary = IngestionPipeline(client, store).ingest_requests(
        [RequestSpec("circuit_info", {"circuit_key": 153, "year": 2026})]
    )
    assert summary.status == "completed"
    assert summary.successful == 1
    assert summary.failed == 0
    assert store.record_response.call_args.kwargs["http_status"] == 404
    assert store.record_response.call_args.kwargs["endpoint"] == "circuit_info"
    store.ingest_records.assert_not_called()
