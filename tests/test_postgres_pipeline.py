import json
import os
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

from f1_analytics.cli import SampleClient  # noqa: E402
from f1_analytics.pipeline import IngestionPipeline, RequestSpec  # noqa: E402
from f1_analytics.raw_store import RawStore  # noqa: E402
from f1_analytics.transform import PandasTreatment, TreatmentStore  # noqa: E402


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

        result = PandasTreatment(store.records_by_endpoint()).build()
        TreatmentStore(store.connection).write(result)

        with store.connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM mart.driver_lap_metrics")
            assert cursor.fetchone()[0] > 0
            cursor.execute("SELECT count(*) FROM mart.driver_session_summary")
            assert cursor.fetchone()[0] > 0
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
