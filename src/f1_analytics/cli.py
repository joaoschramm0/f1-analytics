from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from .pipeline import IngestionPipeline, RequestSpec
from .raw_store import RawStore
from .source import FetchAttempt, FetchResult, OpenF1Client
from .transform import PandasTreatment, TreatmentStore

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
        summary = IngestionPipeline(OpenF1Client(), store).ingest_meeting(args.meeting_key)
        print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
    finally:
        store.close()


def treat(args) -> None:
    store = store_from_args(args)
    try:
        records = store.records_by_endpoint(latest=True)
        result = PandasTreatment(records).build()
        TreatmentStore(store.connection).write(result)
        print(
            json.dumps(
                {name: len(frame) for name, frame in result.frames.items()},
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenF1 ingestion and treatment pipeline")
    parser.add_argument("--database-url", default=DEFAULT_DSN)
    parser.add_argument("--schema-file", default="database/schema.sql")
    subparsers = parser.add_subparsers(dest="command", required=True)

    samples = subparsers.add_parser(
        "ingest-samples", help="Load the generated API sample JSON into RAW"
    )
    samples.add_argument("--samples", default="tmp/openf1_api_samples.json")
    samples.set_defaults(function=ingest_samples)

    meeting = subparsers.add_parser("ingest-meeting", help="Fetch and ingest a complete meeting")
    meeting.add_argument("meeting_key", type=int)
    meeting.set_defaults(function=ingest_meeting)

    treatment = subparsers.add_parser(
        "treat", help="Build typed core tables and Dashboard metrics from RAW"
    )
    treatment.set_defaults(function=treat)

    args = parser.parse_args()
    args.function(args)


if __name__ == "__main__":
    main()
