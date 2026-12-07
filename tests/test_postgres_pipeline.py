import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

from f1_analytics.cli import SampleClient  # noqa: E402
from f1_analytics.pipeline import IngestionPipeline, RequestSpec  # noqa: E402
from f1_analytics.raw_store import RawStore  # noqa: E402
from f1_analytics.transform import PandasTreatment, TreatmentStore  # noqa: E402
from f1_analytics.validation import PipelineValidator  # noqa: E402


@pytest.mark.integration
def test_samples_run_from_raw_to_dashboard_tables():
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        pytest.skip("DATABASE_URL não configurada")

    sample_path = Path("tmp/openf1_api_samples.json")
    sample = json.loads(sample_path.read_text(encoding="utf-8"))["endpoints"]
    store = RawStore.from_dsn(dsn)
    store.initialize("database/schema.sql")
    try:
        requests = [
            RequestSpec(
                endpoint,
                item.get("request", {}).get("params", {}),
                item.get("request", {}).get("url"),
            )
            for endpoint, item in sample.items()
        ]
        summary = IngestionPipeline(SampleClient(sample_path), store).ingest_requests(
            requests, {"fixture": str(sample_path)}
        )
        assert summary.successful == len(requests)
        assert store.count("raw.api_responses") >= len(requests)
        assert store.count("raw.api_records") > 0

        result = PandasTreatment(store.records_by_endpoint(meeting_key=1219)).build()
        session_keys = [
            int(value) for value in result.frames["sessions"]["session_key"].dropna().tolist()
        ]
        TreatmentStore(store.connection).write(
            result,
            scope={
                "meeting_keys": [1219],
                "session_keys": session_keys,
                "circuit_years": [],
            },
        )

        with store.connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM mart.driver_lap_metrics")
            assert cursor.fetchone()[0] > 0
            cursor.execute("SELECT count(*) FROM mart.driver_session_summary")
            assert cursor.fetchone()[0] > 0
            cursor.execute("SELECT count(*) FROM mart.meeting_overview")
            assert cursor.fetchone()[0] > 0
            cursor.execute("SELECT count(*) FROM mart.driver_session_overview")
            assert cursor.fetchone()[0] > 0

        report = PipelineValidator(store.connection).validate(meeting_key=1219)
        assert report.valid, report.to_dict()
    finally:
        with store.connection.cursor() as cursor:
            cursor.execute("TRUNCATE raw.ingestion_runs CASCADE")
            cursor.execute(
                "TRUNCATE core.meetings, core.sessions, core.driver_entries, core.circuit_versions, core.track_reference_points, core.track_corners, core.laps, core.car_telemetry, core.location_samples, core.stints, core.weather, core.session_results, core.qualifying_results, core.starting_grid, core.position_samples, core.interval_samples, core.pit_stops, core.race_control_events, core.overtakes CASCADE"
            )
            cursor.execute(
                "TRUNCATE mart.driver_session_summary, mart.driver_lap_metrics, mart.driver_track_metrics CASCADE"
            )
        store.connection.commit()
        store.close()


@pytest.mark.integration
def test_raw_replay_is_idempotent_and_changed_payload_is_versioned():
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        pytest.skip("DATABASE_URL não configurada")

    store = RawStore.from_dsn(dsn)
    store.initialize("database/schema.sql")
    run_ids = []
    response_ids = []
    meeting_key = 999001
    try:
        payload_v1 = [{"meeting_key": meeting_key, "year": 2026, "meeting_name": "Test GP"}]
        payload_v2 = [{"meeting_key": meeting_key, "year": 2026, "meeting_name": "Test GP Updated"}]
        for payload in (payload_v1, payload_v1, payload_v2):
            run_id = store.start_run({"meeting_key": meeting_key})
            response_id = store.record_response(
                run_id,
                "meetings",
                "https://api.openf1.org/v1/meetings",
                {"meeting_key": meeting_key},
                1,
                200,
                datetime.now(UTC),
                1,
                payload,
                None,
            )
            store.ingest_records(response_id, "meetings", payload)
            store.finish_run(run_id, "completed", 1, 1, 0, 1)
            run_ids.append(run_id)
            response_ids.append(response_id)

        with store.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*) FROM raw.api_records
                 WHERE endpoint = 'meetings'
                   AND source_key->>'meeting_key' = %s
                """,
                (str(meeting_key),),
            )
            assert cursor.fetchone()[0] == 2
            cursor.execute(
                """
                SELECT count(*) FROM raw.response_records
                 WHERE response_id = ANY(%s)
                """,
                (response_ids,),
            )
            assert cursor.fetchone()[0] == 3
    finally:
        with store.connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM raw.response_records WHERE response_id = ANY(%s)", (response_ids,)
            )
            cursor.execute(
                "DELETE FROM raw.api_responses WHERE response_id = ANY(%s)", (response_ids,)
            )
            cursor.execute("DELETE FROM raw.ingestion_runs WHERE run_id = ANY(%s)", (run_ids,))
            cursor.execute(
                """
                DELETE FROM raw.api_records
                 WHERE endpoint = 'meetings'
                   AND source_key->>'meeting_key' = %s
                """,
                (str(meeting_key),),
            )
        store.connection.commit()
        store.close()
