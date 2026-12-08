"""Export the PostgreSQL serving contracts as gzip JSON and archive RAW records."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from fcntl import LOCK_EX, LOCK_SH, flock
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import psycopg

from .live_metadata import ELIGIBLE_LAP, USABLE_SAMPLE, refresh_live_metadata
from .raw_archive import chunks_dir, saved_archives
from .session_types import session_kind

CATEGORIES = ("live", "telemetry", "raw")
SITE_CATEGORIES = ("live", "telemetry")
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
        SELECT driver_number,
            CASE WHEN map_match_quality = 'matched' AND track_position BETWEEN 0 AND 1
                THEN track_position ELSE NULL END AS track_position,
            speed, gear, throttle, brake, rpm, lap_number,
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

RAW_SCOPE_SQL = """
    coalesce(record_payload->>'meeting_key', record_payload->>'meetingKey') = %(meeting)s
    OR coalesce(record_payload->>'session_key', source_key->>'session_key') = ANY(%(sessions)s)
"""

RAW_SQL = f"""
    SELECT endpoint, record_id, source_key::text, record_payload::text,
        source_key_hash, record_hash, first_seen_at
    FROM raw.api_records
    WHERE {RAW_SCOPE_SQL}
        OR (endpoint = 'circuit_info'
            AND coalesce(record_payload->>'circuit_key', record_payload->>'circuitKey',
                         source_key->>'circuit_key') = %(circuit)s
            AND (coalesce(record_payload->>'year', source_key->>'year', %(year)s) = %(year)s
                OR record_id IN (
                    SELECT raw_record_id FROM core.circuit_versions
                    WHERE meeting_key = %(meeting_id)s AND raw_record_id IS NOT NULL
                )))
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
        archives = saved_archives(cursor, session_keys)
    for _, archive in archives:
        source = archive.verify(chunks_dir())
        target = stage / archive.path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.hardlink_to(source)
        except OSError:
            shutil.copyfile(source, target)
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
                "meeting_id": meeting["meeting_key"],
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


def _r2_client(workers: int = 1):
    missing = [name for name in R2_SETTINGS if not os.getenv(name)]
    if missing:
        raise ValueError("Variáveis R2 ausentes: " + ", ".join(missing))
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise ValueError("Instale f1-analytics[export] para enviar ao R2.") from exc
    endpoint, bucket, access_key, secret = (os.environ[name] for name in R2_SETTINGS)
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret,
        region_name="auto",
        config=Config(max_pool_connections=max(10, workers)),
    )
    return client, bucket


def _upload(client, bucket: str, stage: Path, relative: Path) -> None:
    if relative.suffix == ".gz":
        headers = {
            "ContentType": "application/json",
            "ContentEncoding": "gzip",
            "CacheControl": "public, max-age=31536000, immutable",
        }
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


def file_entry(root: Path, path: Path) -> dict:
    with (root / path).open("rb") as file:
        return {
            "bytes": os.fstat(file.fileno()).st_size,
            "sha256": hashlib.file_digest(file, "sha256").hexdigest(),
        }


def _chunk_inventory(root: Path, categories: tuple[str, ...], verify_manifest: bool) -> dict:
    inventory = {}
    for category in dict.fromkeys(categories):
        pattern = "*.parquet" if category == "raw" else "*.json.gz"
        for path in sorted((root / category).rglob(pattern)):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if not path.resolve().is_relative_to(root / category) or (root / category).is_symlink():
                raise ValueError(f"Arquivo fora do diretório da categoria: {relative}")
            inventory[relative.as_posix()] = (
                file_entry(root, relative) if verify_manifest else {"bytes": path.stat().st_size}
            )
    if verify_manifest:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest.get("artifacts"), dict):
            raise ValueError("O manifesto precisa conter o inventário de hashes e tamanhos.")
        expected = {
            key: entry
            for key, entry in manifest["artifacts"].items()
            if key.partition("/")[0] in categories
        }
        for key in sorted(inventory.keys() | expected.keys()):
            if inventory.get(key) != expected.get(key):
                raise ValueError(f"Arquivo divergente do manifesto: {key}")
    return inventory


def upload_chunks(
    out_dir: Path,
    *,
    categories: tuple[str, ...] = SITE_CATEGORIES,
    workers: int = 16,
    force: bool = False,
    verify_manifest: bool = False,
) -> dict:
    if not categories or set(categories) - set(CATEGORIES):
        raise ValueError("Informe categorias válidas: live, telemetry, raw.")
    if workers < 1:
        raise ValueError("workers deve ser um inteiro positivo.")

    root = Path(out_dir).resolve()
    with (root / ".manifest.lock").open("a") as lock:
        flock(lock, LOCK_SH)
        inventory = _chunk_inventory(root, categories, verify_manifest)
        if not inventory:
            raise ValueError("Nenhum chunk encontrado nas categorias selecionadas.")

        client, bucket = _r2_client(workers)
        existing = {}
        if not force:
            paginator = client.get_paginator("list_objects_v2")
            for category in dict.fromkeys(categories):
                for page in paginator.paginate(Bucket=bucket, Prefix=f"{category}/"):
                    existing.update((obj["Key"], obj["Size"]) for obj in page.get("Contents", []))
        pending = [key for key, entry in inventory.items() if existing.get(key) != entry["bytes"]]

        def send(key: str) -> None:
            _upload(client, bucket, root, Path(key))

        with ThreadPoolExecutor(max_workers=workers) as executor:
            for _ in executor.map(send, pending):
                pass
        return {
            "bucket": bucket,
            "categories": list(dict.fromkeys(categories)),
            "files": len(inventory),
            "bytes": sum(entry["bytes"] for entry in inventory.values()),
            "uploaded_files": len(pending),
            "uploaded_bytes": sum(inventory[key]["bytes"] for key in pending),
            "skipped_files": len(inventory) - len(pending),
        }


def _inventory_stats(inventory: dict) -> dict:
    stats = {category: {"files": 0, "bytes": 0} for category in CATEGORIES}
    for key, entry in inventory.items():
        category = stats[key.split("/", 1)[0]]
        category["files"] += 1
        category["bytes"] += entry["bytes"]
    return stats


def _legacy_inventory(root: Path, manifest: dict) -> dict:
    dirs = [
        root / category / str(row["session_key"])
        for row in manifest["sessions"]
        for category in ("live", "telemetry")
    ] + [root / "raw" / str(row["year"]) / str(row["meeting_key"]) for row in manifest["meetings"]]
    files = {
        path.relative_to(root).as_posix(): file_entry(root, path.relative_to(root))
        for directory in dirs
        if directory.is_dir()
        for path in directory.iterdir()
        if path.is_file() and path.suffix in {".gz", ".parquet"}
    }
    if _inventory_stats(files) != manifest["categories"]:
        raise ValueError("Arquivos do manifesto anterior divergem das contagens registradas.")
    return files


def merge_manifest(root, stage, files, meetings, sessions, include_raw_parquet) -> dict:
    manifest_file = root / "manifest.json"
    old = json.loads(manifest_file.read_text()) if manifest_file.exists() else {}
    all_meetings = {row["meeting_key"]: row for row in old.get("meetings", [])} | meetings
    all_sessions = {
        row["session_key"]: {"window_size_s": old.get("window_size_s"), **row}
        for row in old.get("sessions", [])
    } | {row["session_key"]: row for row in sessions}
    inventory = old.get("artifacts")
    if inventory is None:
        inventory = _legacy_inventory(root, old) if old else {}
    replaced = {
        (category, str(row["session_key"]))
        for row in sessions
        for category in ("live", "telemetry")
    }
    raw_replaced = {(str(row["year"]), str(row["meeting_key"])) for row in meetings.values()}
    inventory = {
        key: entry
        for key, entry in inventory.items()
        if tuple(key.split("/")[:2]) not in replaced
        and not (
            include_raw_parquet
            and key.startswith("raw/")
            and tuple(key.split("/")[1:3]) in raw_replaced
        )
    }
    inventory.update({path.as_posix(): file_entry(stage, path) for path in files})
    prefix_by_meeting = {key: [f"raw/{row['year']}/{key}/"] for key, row in all_meetings.items()}
    for row in all_sessions.values():
        prefix_by_meeting[row["meeting_key"]].extend(
            f"{category}/{row['session_key']}/" for category in ("live", "telemetry")
        )
    window_sizes = {row["window_size_s"] for row in all_sessions.values()}
    return {
        "manifest_version": 2,
        "meetings": list(all_meetings.values()),
        "sessions": list(all_sessions.values()),
        "window_size_s": next(iter(window_sizes)) if len(window_sizes) == 1 else None,
        "categories": _inventory_stats(inventory),
        "per_meeting": {
            str(key): _inventory_stats(
                {
                    path: entry
                    for path, entry in inventory.items()
                    if path.startswith(tuple(prefixes))
                }
            )
            for key, prefixes in prefix_by_meeting.items()
        },
        "artifacts": inventory,
    }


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
            cursor.execute(
                "SELECT session_key FROM mart.session_live_bounds "
                "WHERE session_key = ANY(%s) AND heavy_pruned_at IS NOT NULL",
                ([row[0] for row in selected],),
            )
            if cursor.fetchone():
                raise ValueError(
                    "O escopo contém telemetria já limpa. Refaça a ingestão e o tratamento antes de exportar."
                )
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

        files, _ = _manifest_files(stage)
        with (out_dir / ".manifest.lock").open("a") as lock:
            flock(lock, LOCK_EX)
            manifest = merge_manifest(
                out_dir, stage, files, meetings, sessions, include_raw_parquet
            )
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
        "session_kind": session_kind({"session_type": kind, "session_name": name}),
        "meeting_key": parent,
        "window_size_s": window_size,
        "t_start": start.isoformat() if start is not None else None,
        "t_end": end.isoformat() if end is not None else None,
        "duration_s": duration,
        "total_laps": total_laps,
    }
