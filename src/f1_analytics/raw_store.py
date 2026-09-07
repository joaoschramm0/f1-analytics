from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

PIPELINE_VERSION = "0.1.0"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def source_key(endpoint: str, record: dict[str, Any]) -> dict[str, Any]:
    """Return the endpoint-specific logical key without changing the source payload."""
    keys: dict[str, tuple[str, ...]] = {
        "meetings": ("meeting_key",),
        "sessions": ("session_key",),
        "drivers": ("session_key", "driver_number"),
        "laps": ("session_key", "driver_number", "lap_number"),
        "car_data": ("session_key", "driver_number", "date"),
        "location": ("session_key", "driver_number", "date"),
        "stints": ("session_key", "driver_number", "stint_number"),
        "weather": ("session_key", "date"),
        "session_result": ("session_key", "driver_number"),
        "starting_grid": ("session_key", "driver_number"),
        "position": ("session_key", "driver_number", "date"),
        "intervals": ("session_key", "driver_number", "date"),
        "pit": ("session_key", "driver_number", "lap_number", "date"),
        "race_control": ("session_key", "date", "message"),
        "overtakes": (
            "session_key",
            "date",
            "overtaking_driver_number",
            "overtaken_driver_number",
            "position",
        ),
        "championship_drivers": ("session_key", "driver_number"),
        "championship_teams": ("session_key", "team_name"),
        "team_radio": ("session_key", "driver_number", "date", "recording_url"),
        "circuit_info": ("circuit_key", "year"),
    }
    if endpoint == "circuit_info":
        return {
            "circuit_key": record.get("circuit_key", record.get("circuitKey")),
            "year": record.get("year"),
        }
    fields = keys.get(endpoint)
    if fields is None:
        fields = tuple(sorted(record))
    result = {field: record.get(field) for field in fields}
    if endpoint == "race_control" and record.get("message"):
        result["message_hash"] = hashlib.sha256(record["message"].encode()).hexdigest()
        result.pop("message", None)
    return result


class RawStore:
    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    @classmethod
    def from_dsn(cls, dsn: str) -> RawStore:
        return cls(psycopg.connect(dsn))

    def close(self) -> None:
        self.connection.close()

    def initialize(self, schema_file: str | Path = "database/schema.sql") -> None:
        sql = Path(schema_file).read_text(encoding="utf-8")
        with self.connection.cursor() as cursor:
            cursor.execute(sql)
        self.connection.commit()

    def start_run(self, scope: dict[str, Any] | None = None) -> uuid.UUID:
        run_id = uuid.uuid4()
        now = datetime.now(UTC)
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO raw.ingestion_runs
                    (run_id, source, scope, started_at, status, pipeline_version)
                VALUES (%s, %s, %s, %s, 'running', %s)
                """,
                (run_id, "openf1", Jsonb(scope or {}), now, PIPELINE_VERSION),
            )
        self.connection.commit()
        return run_id

    def finish_run(
        self,
        run_id: uuid.UUID,
        status: str,
        requested: int,
        successful: int,
        failed: int,
        processed_records: int,
        error_message: str | None = None,
    ) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE raw.ingestion_runs
                   SET finished_at = %s,
                       status = %s,
                       requested_count = %s,
                       successful_count = %s,
                       failed_count = %s,
                       processed_record_count = %s,
                       error_message = %s
                 WHERE run_id = %s
                """,
                (
                    datetime.now(UTC),
                    status,
                    requested,
                    successful,
                    failed,
                    processed_records,
                    error_message,
                    run_id,
                ),
            )
        self.connection.commit()

    def record_response(
        self,
        run_id: uuid.UUID,
        endpoint: str,
        request_url: str,
        request_params: dict[str, Any],
        attempt: int,
        http_status: int | None,
        fetched_at: datetime,
        latency_ms: int,
        payload: Any | None,
        error_message: str | None,
    ) -> int:
        payload_hash = sha256_json(payload) if payload is not None else None
        request_fingerprint = sha256_json({"endpoint": endpoint, "params": request_params})
        record_count = (
            len(payload) if isinstance(payload, list) else (1 if payload is not None else 0)
        )
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO raw.api_responses
                    (run_id, endpoint, request_url, request_params,
                     request_fingerprint, attempt, http_status, fetched_at,
                     latency_ms, response_payload, payload_hash, record_count,
                     error_message)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING response_id
                """,
                (
                    run_id,
                    endpoint,
                    request_url,
                    Jsonb(request_params),
                    request_fingerprint,
                    attempt,
                    http_status,
                    fetched_at,
                    latency_ms,
                    Jsonb(payload) if payload is not None else None,
                    payload_hash,
                    record_count,
                    error_message,
                ),
            )
            response_id = cursor.fetchone()[0]
        self.connection.commit()
        return response_id

    def ingest_records(self, response_id: int, endpoint: str, payload: Any) -> int:
        records = payload if isinstance(payload, list) else [payload]
        count = 0
        with self.connection.cursor() as cursor:
            for record in records:
                if not isinstance(record, dict):
                    continue
                key = source_key(endpoint, record)
                key_hash = sha256_json(key)
                record_hash = sha256_json(record)
                cursor.execute(
                    """
                    INSERT INTO raw.api_records
                        (endpoint, source_key, source_key_hash, record_payload,
                         record_hash, first_seen_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (endpoint, source_key_hash, record_hash)
                    DO UPDATE SET endpoint = EXCLUDED.endpoint
                    RETURNING record_id
                    """,
                    (
                        endpoint,
                        Jsonb(key),
                        key_hash,
                        Jsonb(record),
                        record_hash,
                        datetime.now(UTC),
                    ),
                )
                record_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO raw.response_records (response_id, record_id)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (response_id, record_id),
                )
                count += 1
        self.connection.commit()
        return count

    def records(self, endpoint: str | None = None, latest: bool = True) -> list[dict[str, Any]]:
        where = "WHERE endpoint = %s" if endpoint else ""
        params: tuple[Any, ...] = (endpoint,) if endpoint else ()
        if latest:
            query = f"""
                SELECT DISTINCT ON (endpoint, source_key_hash)
                       record_id, endpoint, source_key, record_payload
                  FROM raw.api_records
                  {where}
                 ORDER BY endpoint, source_key_hash, first_seen_at DESC, record_id DESC
            """
        else:
            query = f"""
                SELECT record_id, endpoint, source_key, record_payload
                  FROM raw.api_records
                  {where}
                 ORDER BY record_id
            """
        with self.connection.cursor() as cursor:
            cursor.execute(query, params)
            return [
                {
                    "record_id": row[0],
                    "endpoint": row[1],
                    "source_key": row[2],
                    "payload": row[3],
                }
                for row in cursor.fetchall()
            ]

    def records_by_endpoint(self, latest: bool = True) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in self.records(latest=latest):
            grouped.setdefault(item["endpoint"], []).append(item)
        return grouped

    def count(self, table: str) -> int:
        allowed = {
            "raw.ingestion_runs",
            "raw.api_responses",
            "raw.api_records",
            "raw.response_records",
        }
        if table not in allowed:
            raise ValueError(f"Tabela não permitida: {table}")
        with self.connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) FROM {table}")
            return cursor.fetchone()[0]
