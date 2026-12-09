from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .exporter import CATEGORIES, SITE_CATEGORIES, export_chunks, upload_chunks
from .pipeline import IngestionPipeline, RequestSpec
from .prune import prune_heavy
from .raw_store import RawStore
from .source import FetchAttempt, FetchResult, OpenF1Client
from .transform import (
    PandasTreatment,
    TreatmentStore,
    circuit_map_from_records,
    circuit_session_order,
    has_circuit_map,
)
from .validation import PipelineValidator

DEFAULT_DSN = os.getenv(
    "DATABASE_URL",
    f"postgresql://postgres:postgres@localhost:{os.getenv('POSTGRES_PORT', '55432')}/f1_analytics",
)


class SampleClient:
    def __init__(self, path: Path):
        self.samples = json.loads(path.read_text(encoding="utf-8"))["endpoints"]

    def fetch(self, endpoint, params=None, request_url=None):
        sample = self.samples.get(endpoint, {})
        now = datetime.now(UTC)
        error = sample.get("error")
        payload = sample.get("data") if not error else None
        status = sample.get("status_code", 500 if error else 200)
        url = (
            sample.get("request", {}).get("url")
            or request_url
            or OpenF1Client.build_url("https://api.openf1.org/v1", endpoint, params)
        )
        attempt = FetchAttempt(1, now, 0, status, payload, error)
        return FetchResult(endpoint, url, payload, (attempt,))


def store_from_args(args) -> RawStore:
    store = RawStore.from_dsn(args.database_url)
    store.initialize(args.schema_file)
    return store


def client_from_args(args) -> OpenF1Client:
    return OpenF1Client(
        timeout=args.timeout,
        retries=args.retries,
        backoff=args.backoff,
        max_requests_per_second=args.max_requests_per_second,
        max_requests_per_minute=args.max_requests_per_minute,
    )


def init_database(args) -> None:
    store = store_from_args(args)
    store.close()
    print(json.dumps({"status": "initialized", "database_url": args.database_url}))


def ingest_samples(args) -> None:
    store = store_from_args(args)
    try:
        client = SampleClient(Path(args.samples))
        requests = []
        for endpoint, sample in client.samples.items():
            params = sample.get("request", {}).get("params", {})
            requests.append(RequestSpec(endpoint, params, sample.get("request", {}).get("url")))
        summary = IngestionPipeline(client, store).ingest_requests(
            requests, {"fixture": args.samples}
        )
        print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
    finally:
        store.close()


def ingest_meeting(args) -> None:
    store = store_from_args(args)
    try:
        summary = IngestionPipeline(
            client_from_args(args), store, workers=args.workers
        ).ingest_meeting(args.meeting_key, resume=args.resume)
        print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
    finally:
        store.close()


def ingest_season(args) -> None:
    store = store_from_args(args)
    try:
        summary = IngestionPipeline(
            client_from_args(args), store, workers=args.workers
        ).ingest_season(args.year, resume=args.resume)
        print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
    finally:
        store.close()


def _merge_records(
    target: dict[str, list[dict[str, Any]]], source: dict[str, list[dict[str, Any]]]
):
    for endpoint, records in source.items():
        target.setdefault(endpoint, []).extend(records)


def _records_for_treatment(
    store: RawStore, args
) -> tuple[dict[str, list[dict[str, Any]]], list[int]]:
    if args.meeting_key is not None:
        return store.records_by_endpoint(meeting_key=args.meeting_key), [args.meeting_key]
    if args.year is not None:
        meeting_keys = store.meeting_keys_for_year(args.year)
        records: dict[str, list[dict[str, Any]]] = {}
        for meeting_key in meeting_keys:
            _merge_records(records, store.records_by_endpoint(meeting_key=meeting_key))
        return records, meeting_keys
    return store.records_by_endpoint(), []


def _values(frame, column: str) -> list[int]:
    if column not in frame:
        return []
    values = []
    for value in frame[column].tolist():
        try:
            if value is not None:
                values.append(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(set(values))


def _treatment_scope(result, meeting_keys: list[int]) -> dict[str, Any]:
    frames = result.frames
    session_keys = _values(frames.get("sessions"), "session_key")
    circuit_frame = frames.get("circuit_versions")
    circuit_years: list[tuple[int, int]] = []
    if circuit_frame is not None and not circuit_frame.empty:
        for _, row in circuit_frame.iterrows():
            try:
                circuit_years.append((int(row["circuit_key"]), int(row["year"])))
            except (KeyError, TypeError, ValueError):
                continue
    return {
        "meeting_keys": sorted(set(meeting_keys)),
        "session_keys": session_keys,
        "circuit_years": sorted(set(circuit_years)),
    }


def _meeting_circuit_fallback(store: RawStore, meeting_key: int) -> dict | None:
    meetings = store.records(endpoint="meetings", meeting_key=meeting_key)
    if not meetings:
        return None
    meeting = meetings[0]["payload"]
    if meeting.get("circuit_key") is None or meeting.get("year") is None:
        return None
    maps = store.records(
        endpoint="circuit_info",
        circuit_keys=[int(meeting["circuit_key"])],
        include_request_params=True,
    )
    if has_circuit_map(maps, meeting):
        return None

    sessions = store.records(endpoint="sessions", meeting_key=meeting_key)
    candidates = (item["payload"] for item in sessions if item["payload"].get("session_key"))
    for session in sorted(candidates, key=circuit_session_order):
        inputs = store.circuit_lap_records(int(session["session_key"]))
        synthetic = circuit_map_from_records(meeting, inputs)
        if synthetic is not None:
            return synthetic
    return None


def treat(args) -> None:
    store = store_from_args(args)
    try:
        session_filter = getattr(args, "session_key", None)
        if session_filter is not None:
            session_records = store.records(endpoint="sessions", session_keys=[session_filter])
            if not session_records:
                raise SystemExit(f"Session {session_filter} não encontrada na RAW")
            meeting_keys = [int(session_records[0]["payload"]["meeting_key"])]
        elif args.meeting_key is not None:
            meeting_keys = [args.meeting_key]
        elif args.year is not None:
            meeting_keys = store.meeting_keys_for_year(args.year)
        else:
            meeting_keys = []

        # Real meetings contain millions of telemetry records. Treating one session
        # at a time bounds memory while scoped replacement keeps reruns idempotent.
        if meeting_keys:
            counts: dict[str, int] = {}
            treatment_store = TreatmentStore(store.connection)
            for meeting_key in meeting_keys:
                session_keys = store.session_keys_for_meeting(meeting_key)
                if session_filter is not None:
                    session_keys = [key for key in session_keys if key == session_filter]
                synthetic = _meeting_circuit_fallback(store, meeting_key)
                for session_key in session_keys:
                    records = store.records_for_session(meeting_key, session_key)
                    if synthetic is not None:
                        records.setdefault("circuit_info", []).append(synthetic)
                    result = PandasTreatment(records).build()
                    scope = _treatment_scope(result, [meeting_key])
                    treatment_store.write(result, scope=scope)
                    for name, frame in result.frames.items():
                        counts[name] = counts.get(name, 0) + len(frame)
                    print(
                        json.dumps(
                            {
                                "meeting_key": meeting_key,
                                "session_key": session_key,
                                "status": "treated",
                            }
                        ),
                        flush=True,
                    )
        else:
            records, _ = _records_for_treatment(store, args)
            result = PandasTreatment(records).build()
            TreatmentStore(store.connection).write(result)
            counts = {name: len(frame) for name, frame in result.frames.items()}
        print(json.dumps(counts, ensure_ascii=False, indent=2))
    finally:
        store.close()


def validate(args) -> None:
    store = store_from_args(args)
    try:
        report = PipelineValidator(store.connection).validate(
            year=args.year,
            meeting_key=args.meeting_key,
        )
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        if not report.valid:
            raise SystemExit(1)
    finally:
        store.close()


def export(args) -> None:
    store = store_from_args(args)
    try:
        manifest = export_chunks(
            store.connection,
            args.out_dir,
            meeting_key=args.meeting_key,
            session_key=args.session_key,
            window_size=args.window_size,
            include_raw_parquet=args.include_raw_parquet,
            upload_r2=args.upload_r2,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        store.close()
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def prune(args) -> None:
    store = RawStore.from_dsn(args.database_url)
    try:
        report = prune_heavy(
            store.connection, args.meeting_key, args.chunks_dir, confirm=args.confirm
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        store.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))


def upload(args) -> None:
    try:
        report = upload_chunks(
            args.out_dir,
            categories=tuple(args.categories),
            workers=args.workers,
            force=args.force,
            verify_manifest=args.verify_manifest,
        )
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, ensure_ascii=False, indent=2))


def _add_scope_arguments(parser, include_session: bool = False) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--year", type=int, help="Filtrar a temporada")
    group.add_argument("--meeting-key", type=int, help="Filtrar um meeting")
    if include_session:
        group.add_argument("--session-key", type=int, help="Filtrar uma session")


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenF1 ingestion and treatment pipeline")
    parser.add_argument("--database-url", default=DEFAULT_DSN)
    parser.add_argument("--schema-file", default="database/schema.sql")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--backoff", type=float, default=0.5)
    parser.add_argument("--max-requests-per-second", type=int, default=3)
    parser.add_argument("--max-requests-per-minute", type=int, default=30)
    parser.add_argument("--workers", type=int, default=3)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="Initialize the PostgreSQL schema")
    init.set_defaults(function=init_database)

    samples = subparsers.add_parser(
        "ingest-samples", help="Load the generated API sample JSON into RAW"
    )
    samples.add_argument("--samples", default="tmp/openf1_api_samples.json")
    samples.set_defaults(function=ingest_samples)

    meeting = subparsers.add_parser("ingest-meeting", help="Fetch and ingest a complete meeting")
    meeting.add_argument("meeting_key", type=int)
    meeting.add_argument(
        "--resume", action="store_true", help="Reuse successful requests from previous runs"
    )
    meeting.set_defaults(function=ingest_meeting)

    season = subparsers.add_parser("ingest-season", help="Discover and ingest a complete season")
    season.add_argument("--year", type=int, required=True)
    season.add_argument(
        "--resume", action="store_true", help="Reuse successful requests from previous runs"
    )
    season.set_defaults(function=ingest_season)

    treatment = subparsers.add_parser(
        "treat", help="Build typed core tables and dashboard metrics from RAW"
    )
    _add_scope_arguments(treatment, include_session=True)
    treatment.set_defaults(function=treat)

    validation = subparsers.add_parser("validate", help="Validate the persisted pipeline contract")
    _add_scope_arguments(validation)
    validation.set_defaults(function=validate)

    chunks = subparsers.add_parser("export-chunks", help="Export static telemetry and live chunks")
    scope = chunks.add_mutually_exclusive_group(required=True)
    scope.add_argument("--meeting-key", type=int)
    scope.add_argument("--session-key", type=int)
    chunks.add_argument("--out-dir", type=Path, default=Path("data/r2-export"))
    chunks.add_argument("--window-size", type=int, default=60)
    chunks.add_argument(
        "--include-raw-parquet",
        action="store_true",
        help="Archive RAW records for the whole meeting, including with --session-key",
    )
    chunks.add_argument("--upload-r2", action="store_true")
    chunks.set_defaults(function=export)

    send = subparsers.add_parser("upload-chunks", help="Upload existing chunks to R2")
    send.add_argument("--out-dir", type=Path, default=Path("data/r2-export"))
    send.add_argument("--categories", nargs="+", choices=CATEGORIES, default=SITE_CATEGORIES)
    send.add_argument("--workers", type=int, default=16)
    send.add_argument(
        "--force", action="store_true", help="Upload even when the object size matches"
    )
    send.add_argument(
        "--verify-manifest", action="store_true", help="Check local sizes and hashes before upload"
    )
    send.set_defaults(function=upload)

    cleanup = subparsers.add_parser(
        "prune-heavy", help="Verify exports and preview heavy row cleanup"
    )
    cleanup.add_argument("--meeting-key", type=int, required=True)
    cleanup.add_argument("--chunks-dir", type=Path, default=Path("data/r2-export"))
    mode = cleanup.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report without deleting (default)")
    mode.add_argument(
        "--confirm", action="store_true", help="Delete only after verifying all exports"
    )
    cleanup.set_defaults(function=prune)

    args = parser.parse_args()
    args.function(args)


if __name__ == "__main__":
    main()
