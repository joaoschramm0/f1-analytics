from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .raw_archive import Archive, chunks_dir, merged_records, saved_archives, write_archive
from .session_types import sprint_qualifiers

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
        self.chunks_dir = chunks_dir()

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

    def successful_response(
        self,
        endpoint: str,
        request_params: dict[str, Any],
        include_payload: bool = False,
    ) -> dict[str, Any] | None:
        """Return a previous successful response for resumable ingestion."""
        request_fingerprint = sha256_json({"endpoint": endpoint, "params": request_params})
        payload_column = "response_payload" if include_payload else "NULL"
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT response_id, request_url, fetched_at, latency_ms,
                       http_status, record_count, {payload_column}, archive_path, archive_sha256,
                       payload_hash
                  FROM raw.api_responses
                 WHERE endpoint = %s
                   AND request_fingerprint = %s
                   AND http_status IS NOT NULL
                   AND http_status < 400
                   AND (archive_path IS NOT NULL OR (response_payload IS NOT NULL
                       AND record_count = (
                           SELECT count(*) FROM raw.response_records rr
                           WHERE rr.response_id = raw.api_responses.response_id
                       )))
                 ORDER BY response_id DESC
                 LIMIT 1
                """,
                (endpoint, request_fingerprint),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        if row[7] is not None:
            try:
                Archive(Path(row[7]), row[8], row[5], row[9]).verify(self.chunks_dir)
            except (OSError, ValueError):
                return None
        return {
            "response_id": row[0],
            "request_url": row[1],
            "fetched_at": row[2],
            "latency_ms": row[3] or 0,
            "http_status": row[4],
            "record_count": row[5],
            "payload": row[6],
        }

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
        *,
        archive_scope: tuple[int, int] | None = None,
    ) -> int:
        request_fingerprint = sha256_json({"endpoint": endpoint, "params": request_params})
        archive = None
        if archive_scope is not None and payload is not None:
            year, meeting = archive_scope
            archive = write_archive(
                self.chunks_dir, endpoint, year, meeting, request_params, payload
            )
        payload_hash = (
            archive.payload_hash
            if archive
            else (sha256_json(payload) if payload is not None else None)
        )
        record_count = len(payload) if isinstance(payload, list) else int(payload is not None)
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO raw.api_responses
                    (run_id, endpoint, request_url, request_params,
                     request_fingerprint, attempt, http_status, fetched_at,
                     latency_ms, response_payload, payload_hash, record_count,
                     error_message, archive_path, archive_sha256)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    Jsonb(payload) if payload is not None and archive is None else None,
                    payload_hash,
                    record_count,
                    error_message,
                    archive.path.as_posix() if archive else None,
                    archive.sha256 if archive else None,
                ),
            )
            response_id = cursor.fetchone()[0]
        self.connection.commit()
        return response_id

    def ingest_records(self, response_id: int, endpoint: str, payload: Any) -> int:
        records = payload if isinstance(payload, list) else [payload]
        prepared = []
        first_seen_at = datetime.now(UTC)
        for record in records:
            if not isinstance(record, dict):
                continue
            key = canonical_json(source_key(endpoint, record))
            body = canonical_json(record)
            prepared.append(
                (
                    endpoint,
                    key,
                    hashlib.sha256(key.encode()).hexdigest(),
                    body,
                    hashlib.sha256(body.encode()).hexdigest(),
                    first_seen_at,
                )
            )
        if not prepared:
            return 0

        with self.connection.cursor() as cursor:
            cursor.execute("""
                CREATE TEMP TABLE incoming_raw_records (
                    endpoint text, source_key jsonb, source_key_hash char(64),
                    record_payload jsonb, record_hash char(64), first_seen_at timestamptz
                ) ON COMMIT DROP
            """)
            with cursor.copy("COPY incoming_raw_records FROM STDIN") as copy:
                for row in prepared:
                    copy.write_row(row)
            cursor.execute("ANALYZE incoming_raw_records")
            cursor.execute("""
                INSERT INTO raw.api_records
                    (endpoint, source_key, source_key_hash, record_payload, record_hash, first_seen_at)
                SELECT endpoint, source_key, source_key_hash, record_payload, record_hash, first_seen_at
                FROM incoming_raw_records
                ORDER BY endpoint, source_key_hash, record_hash
                ON CONFLICT (endpoint, source_key_hash, record_hash) DO NOTHING
            """)
            cursor.execute(
                """
                INSERT INTO raw.response_records (response_id, record_id)
                SELECT %s, record.record_id
                FROM incoming_raw_records incoming
                JOIN raw.api_records record USING (endpoint, source_key_hash, record_hash)
                ON CONFLICT DO NOTHING
                """,
                (response_id,),
            )
        self.connection.commit()
        return len(prepared)

    def meeting_keys_for_year(self, year: int) -> list[int]:
        """Return meeting keys for a season from the latest RAW meeting records."""
        records = self.records(endpoint="meetings", year=year)
        keys = {
            int(item["payload"]["meeting_key"])
            for item in records
            if item["payload"].get("meeting_key")
        }
        return sorted(keys)

    def session_keys_for_meeting(self, meeting_key: int) -> list[int]:
        """Return the sessions belonging to a meeting from the latest RAW view."""
        records = self.records(endpoint="sessions", meeting_key=meeting_key)
        keys = {
            int(item["payload"]["session_key"])
            for item in records
            if item["payload"].get("session_key")
        }
        return sorted(keys)

    def records(
        self,
        endpoint: str | None = None,
        latest: bool = True,
        meeting_key: int | None = None,
        session_keys: Iterable[int] | None = None,
        year: int | None = None,
        circuit_keys: Iterable[int] | None = None,
        include_request_params: bool = False,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if endpoint:
            conditions.append("endpoint = %s")
            params.append(endpoint)
        if meeting_key is not None:
            meeting_value = str(meeting_key)
            session_values = [str(value) for value in (session_keys or [])]
            scope_conditions = [
                "record_payload->>'meeting_key' = %s",
                "record_payload->>'meetingKey' = %s",
            ]
            params.extend([meeting_value, meeting_value])
            if session_values:
                scope_conditions.append(
                    "COALESCE(record_payload->>'session_key', source_key->>'session_key') = ANY(%s)"
                )
                params.append(session_values)
            conditions.append("(" + " OR ".join(scope_conditions) + ")")
        elif session_keys:
            session_values = [str(value) for value in session_keys]
            conditions.append(
                "COALESCE(record_payload->>'session_key', source_key->>'session_key') = ANY(%s)"
            )
            params.append(session_values)
        if year is not None:
            conditions.append("record_payload->>'year' = %s")
            params.append(str(year))
        if circuit_keys:
            values = [str(value) for value in circuit_keys]
            conditions.append(
                "COALESCE(record_payload->>'circuit_key', record_payload->>'circuitKey', "
                "source_key->>'circuit_key') = ANY(%s)"
            )
            params.append(values)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        request_context = "NULL::jsonb AS request_params"
        if include_request_params:
            request_context = """
                (SELECT response.request_params
                   FROM raw.response_records lineage
                   JOIN raw.api_responses response
                     ON response.response_id = lineage.response_id
                  WHERE lineage.record_id = raw.api_records.record_id
                    AND response.http_status < 400
                  ORDER BY response.fetched_at DESC, response.response_id DESC
                  LIMIT 1) AS request_params
            """
        if latest:
            query = f"""
                SELECT DISTINCT ON (endpoint, source_key_hash)
                       record_id, endpoint, source_key, record_payload, {request_context}
                  FROM raw.api_records
                  {where}
                 ORDER BY endpoint, source_key_hash, first_seen_at DESC, record_id DESC
            """
        else:
            query = f"""
                SELECT record_id, endpoint, source_key, record_payload, {request_context}
                  FROM raw.api_records
                  {where}
                 ORDER BY record_id
            """
        with self.connection.cursor() as cursor:
            cursor.execute(query, tuple(params))
            return [
                {
                    "record_id": row[0],
                    "endpoint": row[1],
                    "source_key": row[2],
                    "payload": row[3],
                    "request_params": row[4] or {},
                }
                for row in cursor.fetchall()
            ]

    def records_by_endpoint(
        self,
        latest: bool = True,
        meeting_key: int | None = None,
        year: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        session_keys = (
            self.session_keys_for_meeting(meeting_key) if meeting_key is not None else None
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in self.records(
            latest=latest,
            meeting_key=meeting_key,
            session_keys=session_keys,
            year=year,
        ):
            grouped.setdefault(item["endpoint"], []).append(item)
        if meeting_key is not None:
            circuit_keys = {
                int(item["payload"]["circuit_key"])
                for item in grouped.get("meetings", [])
                if item["payload"].get("circuit_key") is not None
            }
            for item in self.records(
                endpoint="circuit_info",
                latest=latest,
                circuit_keys=circuit_keys,
                include_request_params=True,
            ):
                grouped.setdefault("circuit_info", []).append(item)
        keys = (
            session_keys
            if session_keys is not None
            else [item["payload"]["session_key"] for item in grouped.get("sessions", [])]
        )
        self._merge_archives(grouped, keys)
        return grouped

    def circuit_lap_records(self, session_key: int) -> dict[str, list[dict[str, Any]]]:
        """Read lap timing and GPS without materializing unrelated telemetry."""
        grouped = {
            endpoint: self.records(endpoint=endpoint, session_keys=[session_key])
            for endpoint in ("laps", "location")
        }
        self._merge_archives(grouped, [session_key], endpoints=set(grouped))
        return grouped

    def _merge_archives(self, grouped, session_keys, endpoints=None):
        if session_keys:
            with self.connection.cursor() as cursor:
                archives = saved_archives(cursor, session_keys, latest=True)
            merged_records(
                grouped,
                [
                    (name, archive)
                    for name, archive in archives
                    if endpoints is None or name in endpoints
                ],
                self.chunks_dir,
            )

    def records_for_session(
        self, meeting_key: int, session_key: int, latest: bool = True
    ) -> dict[str, list[dict[str, Any]]]:
        """Load one session plus its meeting and circuit context.

        Keeping telemetry scoped to one session prevents multi-million-row meetings
        from being materialized twice in memory during treatment.
        """
        grouped: dict[str, list[dict[str, Any]]] = {}
        meetings = self.records(endpoint="meetings", latest=latest, meeting_key=meeting_key)
        sessions = self.records(endpoint="sessions", latest=latest, meeting_key=meeting_key)
        grouped["meetings"] = meetings
        grouped["sessions"] = [
            item for item in sessions if item["payload"].get("session_key") == session_key
        ]
        for item in self.records(latest=latest, session_keys=[session_key]):
            if item["endpoint"] not in {"meetings", "sessions", "circuit_info"}:
                grouped.setdefault(item["endpoint"], []).append(item)
        qualifier = sprint_qualifiers(item["payload"] for item in sessions).get(session_key)
        if qualifier is not None:
            grouped["sprint_grid_source"] = self.records(
                endpoint="starting_grid", latest=latest, session_keys=[qualifier]
            )
            grouped["session_context"] = sessions
        circuit_keys = {
            int(item["payload"]["circuit_key"])
            for item in meetings
            if item["payload"].get("circuit_key") is not None
        }
        grouped["circuit_info"] = self.records(
            endpoint="circuit_info",
            latest=latest,
            circuit_keys=circuit_keys,
            include_request_params=True,
        )
        self._merge_archives(grouped, [session_key])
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
