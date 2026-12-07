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
            {"ContentType": "application/json", "ContentEncoding": "gzip"},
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
