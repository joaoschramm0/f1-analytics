import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from f1_analytics.exporter import (
    R2_SETTINGS,
    _json,
    _live_windows,
    _manifest_files,
    _r2_client,
    _upload,
    _write_gzip,
    _write_raw_batch,
    export_chunks,
    file_entry,
    upload_chunks,
)


def test_live_windows_keep_boundary_rows_and_emit_empty_windows():
    start = (0, 44, 59.75, None, 285.0, 7, 100, 0, 11500, 2)
    boundary = (0, 44, 60.0, 0.12, 290.0, 8, 100, 0, 11600, 2)
    next_window = (1, *boundary[1:])
    finish = (3, 1, 190.2, 0.17, 280.0, 6, 98, 0, 11000, 4)
    windows = list(_live_windows(iter([start, boundary, next_window, finish]), 190.2, 60))
    assert windows == [
        {"from": 0, "to": 60, "cars": {"44": [list(start[2:]), list(boundary[2:])]}},
        {"from": 60, "to": 120, "cars": {"44": [list(boundary[2:])]}},
        {"from": 120, "to": 180, "cars": {}},
        {"from": 180, "to": 190.2, "cars": {"1": [list(finish[2:])]}},
    ]
    assert list(_live_windows(iter([]), 60, 60))[-1] == {"from": 60, "to": 60, "cars": {}}


def test_live_export_masks_unmatched_and_prefers_matched_in_same_bucket(isolated_store, tmp_path):
    connection = isolated_store.connection
    with connection.cursor() as cursor:
        cursor.execute("""
            INSERT INTO core.meetings (meeting_key, year) VALUES (1, 2026);
            INSERT INTO core.sessions (session_key, meeting_key) VALUES (10, 1);
            INSERT INTO core.laps (session_key, driver_number, lap_number, date_start, lap_duration)
            VALUES (10, 44, 1, '2026-03-08T00:00:00Z', 60);
            INSERT INTO mart.driver_track_metrics
                (session_key, driver_number, recorded_at, lap_number, track_position,
                 speed, gear, rpm, map_match_quality, raw_metric_version)
            VALUES
                (10, 44, '2026-03-08T00:00:00.100Z', 1, 0.10564, 148, 4, 10200, 'unmatched', 'test'),
                (10, 44, '2026-03-08T00:00:00.200Z', 1, 0.85001, 149, 4, 10250, 'matched', 'test'),
                (10, 44, '2026-03-08T00:00:00.700Z', 1, 0.10564, 112, 3, 10000, 'unmatched', 'test'),
                (10, 44, '2026-03-08T00:00:01.100Z', 2, 1.2, 130, 4, 10100, 'matched', 'test');
        """)
    connection.commit()
    export_chunks(connection, tmp_path, meeting_key=1)
    chunk = json.loads(gzip.decompress((tmp_path / "live/10/w_0.json.gz").read_bytes()))
    assert chunk["cars"]["44"] == [
        [0.2, 0.85001, 149, 4, None, None, 10250, 1],
        [0.7, None, 112, 3, None, None, 10000, 1],
        [1.1, None, 130, 4, None, None, 10100, 2],
    ]


def test_gzip_and_manifest_report_exact_artifact_bytes(tmp_path):
    path = tmp_path / "telemetry/11234/44_2.json.gz"
    payload = _json([[0.125, 0.25, 280, 7, 100, 0, 11500], [0.5, None, 281, 7, 100, 0, None]])
    _write_gzip(path, payload)
    content = path.read_bytes()
    assert gzip.decompress(content).decode() == payload
    _write_gzip(path, payload)
    assert path.read_bytes() == content
    files, stats = _manifest_files(tmp_path)
    assert files == [Path("telemetry/11234/44_2.json.gz")]
    assert stats == {
        "telemetry": {"files": 1, "bytes": len(content)},
        "live": {"files": 0, "bytes": 0},
        "raw": {"files": 0, "bytes": 0},
    }


def test_raw_parquet_preserves_payload_and_uses_zstd(tmp_path):
    arrow = pytest.importorskip("pyarrow")
    parquet = pytest.importorskip("pyarrow.parquet")
    schema = arrow.schema(
        [
            ("record_id", arrow.int64()),
            ("record_payload", arrow.string()),
            ("first_seen_at", arrow.timestamp("us", tz="UTC")),
        ]
    )
    parsed = {"team": "Ação", "time": 12.34}
    timestamp = datetime(2026, 3, 8, tzinfo=UTC)
    path = tmp_path / "raw.parquet"
    with parquet.ParquetWriter(path, schema, compression="zstd") as writer:
        _write_raw_batch(writer, schema, [[123, _json(parsed), timestamp]], arrow)
    exported = parquet.read_table(path).to_pylist()
    assert exported[0]["record_id"] == 123
    assert exported[0]["first_seen_at"] == timestamp
    assert json.loads(exported[0]["record_payload"]) == parsed
    assert parquet.read_metadata(path).row_group(0).column(0).compression == "ZSTD"


def test_r2_headers_and_required_configuration(monkeypatch, tmp_path):
    for name in R2_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="R2_ENDPOINT_URL"):
        _r2_client()

    class Client:
        def upload_file(self, path, bucket, key, **options):
            calls.append((path, bucket, key, options["ExtraArgs"]))

    calls = []
    for name in ["live/11234/w_0.json.gz", "raw/2026/1279/laps.parquet", "manifest.json"]:
        _upload(Client(), "test-bucket", tmp_path, Path(name))
    assert calls == [
        (
            str(tmp_path / "live/11234/w_0.json.gz"),
            "test-bucket",
            "live/11234/w_0.json.gz",
            {
                "ContentType": "application/json",
                "ContentEncoding": "gzip",
                "CacheControl": "public, max-age=31536000, immutable",
            },
        ),
        (
            str(tmp_path / "raw/2026/1279/laps.parquet"),
            "test-bucket",
            "raw/2026/1279/laps.parquet",
            {"ContentType": "application/vnd.apache.parquet"},
        ),
        (
            str(tmp_path / "manifest.json"),
            "test-bucket",
            "manifest.json",
            {"ContentType": "application/json"},
        ),
    ]


@pytest.mark.parametrize("force", [False, True])
def test_upload_defaults_to_site_chunks_and_skips_matching_sizes(monkeypatch, tmp_path, force):
    unchanged = "live/10/w_0.json.gz"
    resized = "live/10/w_60.json.gz"
    missing = "telemetry/10/44_1.json.gz"
    raw = "raw/2026/1279/laps.parquet"
    for key in (unchanged, resized, missing, raw):
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"chunk")
    uploaded = []
    listed = []

    class Client:
        def get_paginator(self, operation):
            assert operation == "list_objects_v2"
            return self

        def paginate(self, *, Bucket, Prefix):
            assert Bucket == "test-bucket"
            listed.append(Prefix)
            if Prefix == "live/":
                yield {"Contents": [{"Key": resized, "Size": 2}]}
                yield {"Contents": [{"Key": unchanged, "Size": 5}]}
            else:
                yield {}

        def upload_file(self, path, bucket, key, **options):
            assert Path(path) == tmp_path / key
            assert bucket == "test-bucket"
            uploaded.append(key)

    def connect(workers):
        assert workers == 2
        return Client(), "test-bucket"

    monkeypatch.setattr("f1_analytics.exporter._r2_client", connect)
    report = upload_chunks(tmp_path, workers=2, force=force)
    assert listed == ([] if force else ["live/", "telemetry/"])
    assert sorted(uploaded) == ([unchanged, resized, missing] if force else [resized, missing])
    assert report["files"] == 3
    assert report["uploaded_files"] == len(uploaded)
    assert report["uploaded_bytes"] == 5 * len(uploaded)
    assert report["skipped_files"] == 3 - len(uploaded)


def test_upload_rejects_same_size_local_change_before_connecting(monkeypatch, tmp_path):
    key = Path("live/10/w_0.json.gz")
    path = tmp_path / key
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"artifacts": {key.as_posix(): file_entry(tmp_path, key)}})
    )
    path.write_bytes(b"new")
    monkeypatch.setattr(
        "f1_analytics.exporter._r2_client", lambda workers: pytest.fail("Connected to R2")
    )
    with pytest.raises(ValueError, match="Arquivo divergente do manifesto"):
        upload_chunks(tmp_path, verify_manifest=True)


@pytest.mark.parametrize(
    ("scope", "error"),
    [
        ({}, "Informe meeting_key ou session_key"),
        ({"meeting_key": 1279, "session_key": 11234}, "Informe meeting_key ou session_key"),
        ({"session_key": 11234, "window_size": 0}, "window_size deve ser"),
    ],
)
def test_export_rejects_invalid_options_before_accessing_database(tmp_path, scope, error):
    with pytest.raises(ValueError, match=error):
        export_chunks(None, tmp_path / "export", **scope)
    assert not (tmp_path / "export").exists()
