"""Export the PostgreSQL serving contracts as gzip JSON and archive RAW records."""

from __future__ import annotations

import gzip
import json
import os
import re
from collections.abc import Iterator
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import psycopg

from .live_metadata import ELIGIBLE_LAP, USABLE_SAMPLE, refresh_live_metadata

CATEGORIES = ("live", "telemetry", "raw")
RAW_BATCH_SIZE = 25_000
R2_SETTINGS = ("R2_ENDPOINT_URL", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")

TELEMETRY_SQL = f"""
    SELECT l.driver_number, l.lap_number, samples.payload
    FROM core.laps l
    JOIN core.driver_entries d USING (session_key, driver_number)
    CROSS JOIN LATERAL (
        SELECT json_agg(json_build_array(
            round(extract(epoch FROM t.recorded_at - l.date_start), 3),
            t.track_position, t.speed, t.gear, t.throttle, t.brake, round(t.rpm)::integer
        ) ORDER BY t.recorded_at)::text AS payload
        FROM mart.driver_track_metrics t
        WHERE {USABLE_SAMPLE}
        HAVING count(*) >= 2
    ) samples
    WHERE l.session_key = %s AND {ELIGIBLE_LAP}
    ORDER BY l.driver_number, l.lap_number
"""

# SQL windows are inclusive at both ends. A sample on a boundary is eligible
# for both adjacent windows, whose bucket winners are chosen independently.
LIVE_SQL = """
    WITH samples AS (
        SELECT driver_number, track_position, speed, gear, throttle, brake, rpm, lap_number,
            recorded_at, extract(epoch FROM recorded_at - %(start)s::timestamptz) AS t_s
        FROM mart.driver_track_metrics
        WHERE session_key = %(session)s AND recorded_at BETWEEN %(start)s AND %(end)s
    ), buckets AS (
        SELECT *, floor(t_s / %(window)s)::integer AS window_index, floor(t_s * 2) AS bucket
        FROM samples
    )
    SELECT DISTINCT ON (w.window_index, driver_number, bucket)
        w.window_index, driver_number, t_s::double precision,
        round(track_position::numeric, 5)::double precision, speed, gear, throttle, brake, rpm,
        lap_number
    FROM buckets
    CROSS JOIN LATERAL (
        VALUES (buckets.window_index),
            (CASE WHEN t_s = buckets.window_index * %(window)s THEN buckets.window_index - 1 END)
    ) AS w(window_index)
    WHERE w.window_index >= 0
    ORDER BY w.window_index, driver_number, bucket, (track_position IS NULL), recorded_at
"""

SESSION_SCOPE_SQL = """
    SELECT s.session_key, s.session_name, s.session_type, m.meeting_key, m.meeting_name, m.year,
        m.circuit_key
    FROM core.sessions s
    JOIN core.meetings m USING (meeting_key)
    WHERE (%(meeting)s::bigint IS NULL OR m.meeting_key = %(meeting)s)
        AND (%(session)s::bigint IS NULL OR s.session_key = %(session)s)
    ORDER BY s.session_key
"""

RAW_SQL = """
    SELECT endpoint, record_id, source_key::text, record_payload::text,
        source_key_hash, record_hash, first_seen_at
    FROM raw.api_records
    WHERE coalesce(record_payload->>'meeting_key', record_payload->>'meetingKey') = %(meeting)s
        OR coalesce(record_payload->>'session_key', source_key->>'session_key') = ANY(%(sessions)s)
        OR (endpoint = 'circuit_info'
            AND coalesce(record_payload->>'circuit_key', record_payload->>'circuitKey',
                         source_key->>'circuit_key') = %(circuit)s
            AND coalesce(record_payload->>'year', source_key->>'year', %(year)s) = %(year)s)
    ORDER BY endpoint, record_id
"""


def _write_gzip(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(payload.encode(), compresslevel=6, mtime=0))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _live_windows(
    rows: Iterator[tuple], duration_s: float, window_size: int
) -> Iterator[dict[str, Any]]:
    grouped = iter(groupby(rows, key=lambda row: row[0]))
    next_window = next(grouped, None)
    for index in range(int(duration_s // window_size) + 1):
        cars: dict[str, list] = {}
        if next_window is not None and next_window[0] == index:
            for _, driver, *sample in next_window[1]:
                cars.setdefault(str(driver), []).append(sample)
            next_window = next(grouped, None)
        start = index * window_size
        yield {"from": start, "to": min(duration_s, start + window_size), "cars": cars}


def _raw_scope(cursor, meeting_key):
    # Also include archived sessions that have not been treated.
    cursor.execute(
        """
        SELECT session_key::text FROM core.sessions WHERE meeting_key = %(meeting)s
        UNION
        SELECT coalesce(r.record_payload->>'session_key', r.source_key->>'session_key')
        FROM raw.api_records r
        WHERE r.endpoint = 'sessions'
            AND coalesce(r.record_payload->>'meeting_key', r.record_payload->>'meetingKey')
                = %(meeting_text)s
        """,
        {"meeting": meeting_key, "meeting_text": str(meeting_key)},
    )
    return [key for (key,) in cursor.fetchall() if key is not None]


def _archive_raw(connection, stage: Path, meeting: dict, arrow, parquet) -> None:
    with connection.cursor() as cursor:
        session_keys = _raw_scope(cursor, meeting["meeting_key"])
    schema = arrow.schema(
        [
            ("record_id", arrow.int64()),
            ("source_key", arrow.string()),
            ("record_payload", arrow.string()),
            ("source_key_hash", arrow.string()),
            ("record_hash", arrow.string()),
            ("first_seen_at", arrow.timestamp("us", tz="UTC")),
        ]
    )
    root = stage / "raw" / str(meeting["year"]) / str(meeting["meeting_key"])
    with connection.cursor(name="export_raw") as cursor:
        cursor.itersize = RAW_BATCH_SIZE
        cursor.execute(
            RAW_SQL,
            {
                "meeting": str(meeting["meeting_key"]),
                "sessions": session_keys,
                "circuit": str(meeting["circuit_key"]),
                "year": str(meeting["year"]),
            },
        )
        for endpoint, records in groupby(cursor, key=lambda row: row[0]):
            if not re.fullmatch(r"[a-z][a-z0-9_]*", endpoint):
                raise ValueError(f"Nome inválido de endpoint RAW: {endpoint!r}")
            root.mkdir(parents=True, exist_ok=True)
            with parquet.ParquetWriter(
                root / (endpoint + ".parquet"), schema, compression="zstd"
            ) as writer:
                batch = []
                for _, *record in records:
                    batch.append(record)
                    if len(batch) == RAW_BATCH_SIZE:
                        _write_raw_batch(writer, schema, batch, arrow)
                        batch.clear()
                if batch:
                    _write_raw_batch(writer, schema, batch, arrow)


def _write_raw_batch(writer, schema, batch, arrow) -> None:
    arrays = [
        arrow.array(column, type=field.type)
        for column, field in zip(zip(*batch, strict=True), schema, strict=True)
    ]
    writer.write_table(arrow.Table.from_arrays(arrays, schema=schema))


def _r2_client():
    missing = [name for name in R2_SETTINGS if not os.getenv(name)]
    if missing:
        raise ValueError("Variáveis R2 ausentes: " + ", ".join(missing))
    try:
        import boto3
    except ImportError as exc:
        raise ValueError("Instale f1-analytics[export] para enviar ao R2.") from exc
    endpoint, bucket, access_key, secret = (os.environ[name] for name in R2_SETTINGS)
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret,
        region_name="auto",
    )
    return client, bucket


def _upload(client, bucket: str, stage: Path, relative: Path) -> None:
    if relative.suffix == ".gz":
        headers = {"ContentType": "application/json", "ContentEncoding": "gzip"}
    elif relative.suffix == ".parquet":
        headers = {"ContentType": "application/vnd.apache.parquet"}
    else:
        headers = {"ContentType": "application/json"}
    client.upload_file(str(stage / relative), bucket, relative.as_posix(), ExtraArgs=headers)


def _manifest_files(stage: Path) -> tuple[list[Path], dict]:
    files = sorted(path.relative_to(stage) for path in stage.rglob("*") if path.is_file())
    stats = {category: {"files": 0, "bytes": 0} for category in CATEGORIES}
    for relative in files:
        category = stats[relative.parts[0]]
        category["files"] += 1
        category["bytes"] += (stage / relative).stat().st_size
    return files, stats


def export_chunks(
    connection: psycopg.Connection,
    out_dir: Path,
    *,
    meeting_key: int | None = None,
    session_key: int | None = None,
    window_size: int = 60,
    include_raw_parquet: bool = False,
    upload_r2: bool = False,
) -> dict:
    if (meeting_key is None) == (session_key is None):
        raise ValueError("Informe meeting_key ou session_key.")
    if not 1 <= window_size <= 2147483647:
        raise ValueError("window_size deve ser um inteiro positivo de até 2147483647 segundos.")
    if include_raw_parquet:
        try:
            import pyarrow
            import pyarrow.parquet
        except ImportError as exc:
            raise ValueError("Instale f1-analytics[export] para exportar RAW em Parquet.") from exc
    r2 = _r2_client() if upload_r2 else None

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".export-", dir=out_dir) as directory, connection.transaction():
        stage = Path(directory)
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute(SESSION_SCOPE_SQL, {"meeting": meeting_key, "session": session_key})
            selected = cursor.fetchall()
        if not selected:
            raise ValueError("O escopo informado não contém sessões tratadas.")
        sessions = []
        meetings = {}
        for key, name, kind, parent, meeting_name, year, circuit in selected:
            meetings[parent] = {
                "meeting_key": parent,
                "meeting_name": meeting_name,
                "year": year,
                "circuit_key": circuit,
            }
            sessions.append(
                _export_session(connection, stage, key, name, kind, parent, window_size)
            )

        if include_raw_parquet:
            for meeting in meetings.values():
                _archive_raw(connection, stage, meeting, pyarrow, pyarrow.parquet)

        files, stats = _manifest_files(stage)
        manifest = {
            "meetings": list(meetings.values()),
            "sessions": sessions,
            "window_size_s": window_size,
            "categories": stats,
        }
        manifest_file = Path("manifest.json")
        (stage / manifest_file).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
        if r2:
            for relative in [*files, manifest_file]:
                _upload(*r2, stage, relative)
        for relative in [*files, manifest_file]:
            target = out_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / relative).replace(target)
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE mart.session_live_bounds SET exported_at = clock_timestamp() "
                "WHERE session_key = ANY(%s)",
                ([row[0] for row in selected],),
            )
    return manifest


def _export_session(connection, stage, key, name, kind, parent, window_size) -> dict:
    with connection.cursor() as cursor:
        start, end, duration, total_laps = refresh_live_metadata(
            cursor, key, window_size=window_size
        )
    with connection.cursor(name="export_telemetry") as cursor:
        cursor.execute(TELEMETRY_SQL, (key,))
        for driver, lap, payload in cursor:
            _write_gzip(stage / "telemetry" / str(key) / f"{driver}_{lap}.json.gz", payload)
    if start is not None:
        with connection.cursor(name="export_live") as cursor:
            cursor.execute(
                LIVE_SQL, {"session": key, "start": start, "end": end, "window": window_size}
            )
            for window in _live_windows(iter(cursor), duration, window_size):
                path = stage / "live" / str(key) / f"w_{window['from']}.json.gz"
                _write_gzip(path, _json(window))
    return {
        "session_key": key,
        "session_name": name,
        "session_type": kind,
        "meeting_key": parent,
        "t_start": start.isoformat() if start is not None else None,
        "t_end": end.isoformat() if end is not None else None,
        "duration_s": duration,
        "total_laps": total_laps,
    }
