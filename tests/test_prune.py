import json
from datetime import UTC, datetime

import pytest
from psycopg import sql

from f1_analytics.exporter import export_chunks
from f1_analytics.prune import prune_heavy


def seed(store):
    at = datetime(2026, 3, 1, tzinfo=UTC)
    with store.connection.cursor() as cursor:
        cursor.execute("""
            INSERT INTO core.meetings(meeting_key, year, meeting_name)
            VALUES (1, 2026, 'One'), (2, 2026, 'Two');
            INSERT INTO core.sessions(session_key, meeting_key, session_name, session_type)
            VALUES (11, 1, 'Sprint', 'Race'), (22, 2, 'Race', 'Race');
            INSERT INTO core.driver_entries(session_key, driver_number) VALUES (11, 4), (22, 4);
            INSERT INTO core.laps
                (session_key, driver_number, lap_number, date_start,
                 duration_sector_1, duration_sector_2, duration_sector_3, lap_duration)
            VALUES (11, 4, 1, '2026-03-01T00:00:00Z', 20, 20, 21, 61),
                   (22, 4, 1, '2026-03-01T00:00:00Z', 20, 20, 21, 61);
            INSERT INTO mart.driver_lap_metrics(session_key, driver_number, lap_number, raw_metric_version)
            VALUES (11, 4, 1, 'test'), (22, 4, 1, 'test');
            INSERT INTO core.car_telemetry(session_key, driver_number, recorded_at)
            SELECT session_key, 4, '2026-03-01T00:00:00Z' FROM core.sessions;
            INSERT INTO core.location_samples(session_key, driver_number, recorded_at)
            SELECT session_key, 4, '2026-03-01T00:00:00Z' FROM core.sessions;
            INSERT INTO mart.driver_track_metrics
                (session_key, driver_number, lap_number, recorded_at, speed, track_position,
                 join_quality, map_match_quality, raw_metric_version)
            SELECT session_key, 4, 1, sample, 200, 0.1, 'matched', 'matched', 'test'
            FROM core.sessions CROSS JOIN (VALUES ('2026-03-01T00:00:00Z'::timestamptz),
                                                  ('2026-03-01T00:01:00Z'::timestamptz)) times(sample);
        """)
    store.connection.commit()
    run = store.start_run()
    sessions = [{"meeting_key": 1, "session_key": 11}, {"meeting_key": 2, "session_key": 22}]
    response = store.record_response(
        run, "sessions", "https://example.invalid", {"year": 2026}, 1, 200, at, 10, sessions, None
    )
    store.ingest_records(response, "sessions", sessions)
    for session in sessions:
        params = {"session_key": session["session_key"]}
        payload = [{**session, "driver_number": 4, "date": at.isoformat()}]
        response = store.record_response(
            run, "car_data", "https://example.invalid", params, 1, 200, at, 10, payload, None
        )
        assert store.successful_response("car_data", params) is None
        store.ingest_records(response, "car_data", payload)
        assert store.successful_response("car_data", params) is not None
    store.connection.commit()


def keys(store, table):
    with store.connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("SELECT session_key FROM {}").format(sql.Identifier(*table.split(".")))
        )
        result = [row[0] for row in cursor]
    store.connection.commit()
    return result


def test_prune_requires_complete_exports_and_deletes_only_confirmed_scope(isolated_store, tmp_path):
    store = isolated_store
    with store.connection.cursor() as cursor:
        cursor.execute("""
            SELECT pg_get_indexdef(indexrelid, 1, false)
            FROM pg_index
            WHERE indexrelid = 'raw.response_records_record_id_idx'::regclass
              AND indrelid = 'raw.response_records'::regclass
              AND indisvalid AND indpred IS NULL AND indnkeyatts = 1
        """)
        assert cursor.fetchone() == ("record_id",)
    store.connection.commit()
    seed(store)
    chunks = tmp_path / "chunks"
    export_chunks(store.connection, chunks, meeting_key=1, include_raw_parquet=True)
    original = chunks / "live/11/w_0.json.gz"
    before = original.stat()
    export_chunks(store.connection, chunks, meeting_key=2, include_raw_parquet=True)
    after = original.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)
    manifest = json.loads((chunks / "manifest.json").read_text())
    assert {s["session_kind"] for s in manifest["sessions"]} == {"sprint", "race"}
    assert set(manifest["per_meeting"]) == {"1", "2"}

    with store.connection.cursor() as cursor:
        cursor.execute(
            "UPDATE mart.session_live_bounds SET exported_at=NULL WHERE session_key=11 RETURNING t_end"
        )
        cursor.fetchone()
    store.connection.commit()
    with pytest.raises(ValueError, match="Exportação incompleta"):
        prune_heavy(store.connection, 1, chunks, confirm=True)
    assert sorted(keys(store, "core.car_telemetry")) == [11, 22]
    export_chunks(store.connection, chunks, meeting_key=1, include_raw_parquet=True)

    archive = chunks / "raw/2026/1/car_data.parquet"
    good = archive.read_bytes()
    archive.unlink()
    with pytest.raises(ValueError, match="Arquivo requerido ausente"):
        prune_heavy(store.connection, 1, chunks, confirm=True)
    archive.write_bytes(good)
    lap = chunks / "telemetry/11/4_1.json.gz"
    good = lap.read_bytes()
    lap.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    with pytest.raises(ValueError, match="diverge do manifesto"):
        prune_heavy(store.connection, 1, chunks, confirm=True)
    lap.write_bytes(good)

    expected = prune_heavy(store.connection, 1, chunks)
    assert expected["dry_run"]
    assert expected["tables"]["mart.driver_track_metrics"]["rows_remove"] == 2
    assert expected["tables"]["raw.api_responses"]["rows_remove"] == 1
    assert sorted(keys(store, "core.car_telemetry")) == [11, 22]

    actual = prune_heavy(store.connection, 1, chunks, confirm=True)
    assert not actual["dry_run"]
    assert actual["totals"] == expected["totals"]
    for table in ("core.car_telemetry", "core.location_samples", "mart.driver_track_metrics"):
        assert set(keys(store, table)) == {22}
    for table in ("core.laps", "mart.driver_lap_metrics", "mart.session_live_bounds"):
        assert sorted(keys(store, table)) == [11, 22]
    with store.connection.cursor() as cursor:
        cursor.execute("SELECT DISTINCT record_payload->>'meeting_key' FROM raw.api_records")
        assert cursor.fetchall() == [("2",)]
        cursor.execute(
            "SELECT count(*) FROM raw.api_responses WHERE request_params = '{\"year\":2026}'"
        )
        assert cursor.fetchone() == (1,)
        cursor.execute("SELECT count(*) FROM raw.response_records")
        assert cursor.fetchone() == (2,)
    store.connection.commit()
    with pytest.raises(ValueError, match="telemetria já limpa"):
        export_chunks(store.connection, chunks, meeting_key=1)


def test_direct_parquet_ingestion_resume_treatment_validation_and_export(
    isolated_store, tmp_path, monkeypatch
):
    from f1_analytics.pipeline import IngestionPipeline, RequestSpec
    from f1_analytics.source import FetchAttempt, FetchResult
    from f1_analytics.transform import PandasTreatment
    from f1_analytics.validation import PipelineValidator, ValidationReport

    store = isolated_store
    seed(store)
    chunks = tmp_path / "raw-chunks"
    monkeypatch.setenv("F1_CHUNKS_DIR", str(chunks))
    store.chunks_dir = chunks
    at = datetime(2026, 3, 1, tzinfo=UTC)
    params = {"session_key": 11, "driver_number": 4}
    car = [
        {
            "session_key": 11,
            "driver_number": 4,
            "meeting_key": 1,
            "date": "2026-03-01T00:00:01Z",
            "speed": 215,
            "rpm": 11000,
            "throttle": 90,
            "brake": 0,
        }
    ]
    location = [
        {
            "session_key": 11,
            "driver_number": 4,
            "meeting_key": 1,
            "date": "2026-03-01T00:00:01Z",
            "x": 1,
            "y": 2,
            "z": 3,
        }
    ]

    class Client:
        calls = []

        def fetch(self, endpoint, params, _url):
            self.calls.append((endpoint, params))
            payload = car if endpoint == "car_data" else location
            return FetchResult(
                endpoint,
                "https://example.invalid",
                payload,
                (FetchAttempt(1, at, 1, 200, payload, None),),
            )

    client = Client()
    pipeline = IngestionPipeline(client, store)
    run = store.start_run({"meeting_key": 1})
    laps = [
        {
            "meeting_key": 1,
            "session_key": 11,
            "driver_number": 4,
            "lap_number": 1,
            "date_start": at.isoformat(),
            "lap_duration": 61,
        }
    ]
    response = store.record_response(
        run, "laps", "https://example.invalid", {"year": 2026}, 1, 200, at, 10, laps, None
    )
    store.ingest_records(response, "laps", laps)
    previous = store.count("raw.api_records")
    for endpoint in ("car_data", "location"):
        request = RequestSpec(endpoint, params, archive_scope=(2026, 1))
        assert pipeline._execute(run, request, resume=False)[1] == 1
        assert pipeline._execute(run, request, resume=True)[1] == 0
    assert len(client.calls) == 2
    assert store.count("raw.api_records") == previous

    with store.connection.cursor() as cursor:
        cursor.execute(
            "SELECT archive_path, response_payload, record_count FROM raw.api_responses "
            "WHERE run_id=%s AND archive_path IS NOT NULL",
            (run,),
        )
        saved = cursor.fetchall()
    assert len(saved) == 2 and all(
        path and payload is None and count == 1 for path, payload, count in saved
    )
    first = chunks / saved[0][0]
    mtime = first.stat().st_mtime_ns
    grouped = store.records_for_session(1, 11)
    assert len(grouped["car_data"]) == 2
    assert grouped["location"][0]["payload"] == location[0]
    frames = PandasTreatment(grouped).build().frames
    assert 215 in frames["car_telemetry"]["speed"].tolist()
    assert 3 in frames["location_samples"]["z"].tolist()
    report = ValidationReport({})
    PipelineValidator(store.connection)._check_raw_lineage(report, [1])
    assert report.valid and report.checks["raw_parquet_record_count"] == 2
    store.connection.commit()

    manifest = export_chunks(store.connection, chunks, meeting_key=1, include_raw_parquet=True)
    assert all(path in manifest["artifacts"] for path, _, _ in saved)
    assert first.stat().st_mtime_ns == mtime
    report = prune_heavy(store.connection, 1, chunks)
    assert report["dry_run"]
    assert report["tables"]["raw.api_responses"]["rows_remove"] == 1

    first.unlink()
    broken = ValidationReport({})
    PipelineValidator(store.connection)._check_raw_lineage(broken, [1])
    assert any(issue.code == "invalid_raw_parquet" for issue in broken.errors)
