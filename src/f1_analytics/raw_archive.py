"""Immutable OpenF1 telemetry shards, with lightweight PostgreSQL references."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

ENDPOINTS = frozenset({"car_data", "location"})
DEFAULT_CHUNKS_DIR = Path("data/r2-export")


def chunks_dir() -> Path:
    return Path(os.getenv("F1_CHUNKS_DIR", str(DEFAULT_CHUNKS_DIR)))


def _arrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ValueError(
            "Instale f1-analytics[export] para usar a telemetria RAW em Parquet."
        ) from exc
    return pa, pq


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


@dataclass(frozen=True)
class Archive:
    path: Path
    sha256: str
    count: int
    payload_hash: str

    def file(self, root: Path) -> Path:
        if (
            self.path.is_absolute()
            or ".." in self.path.parts
            or self.path.parts[:1] != ("raw",)
            or self.path.suffix != ".parquet"
        ):
            raise ValueError(f"Caminho de arquivo RAW inválido: {self.path}")
        path = root / self.path
        if (
            not path.is_file()
            or path.is_symlink()
            or not path.resolve().is_relative_to(root.resolve())
        ):
            raise ValueError(f"Arquivo RAW ausente: {self.path}")
        return path

    def verify(self, root: Path) -> Path:
        path = self.file(root)
        if checksum(path) != self.sha256:
            raise ValueError(f"Arquivo RAW inválido: {self.path}")
        _, pq = _arrow()
        if pq.read_metadata(path).num_rows != self.count:
            raise ValueError(f"Contagem RAW divergente: {self.path}")
        return path

    def records(self, root: Path):
        _, pq = _arrow()
        for batch in pq.ParquetFile(self.verify(root)).iter_batches(columns=["record_payload"]):
            for value in batch.column(0):
                yield {"record_id": None, "payload": json.loads(value.as_py())}


def write_archive(
    root: Path, endpoint: str, year: int, meeting: int, params, payload: list
) -> Archive:
    if endpoint not in ENDPOINTS or not isinstance(payload, list):
        raise ValueError("Formato inválido de telemetria RAW.")
    pa, pq = _arrow()
    session = int(params["session_key"])
    driver = int(params["driver_number"])
    values = []
    digest = hashlib.sha256(b"[")
    for record in payload:
        if (
            not isinstance(record, dict)
            or record.get("meeting_key") != meeting
            or record.get("session_key") != session
            or record.get("driver_number") != driver
        ):
            raise ValueError(f"Registro RAW fora do escopo de {endpoint}/{session}/{driver}.")
        data = json.dumps(
            record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if values:
            digest.update(b",")
        digest.update(data.encode())
        values.append(data)
    digest.update(b"]")
    payload_hash = digest.hexdigest()
    branch = Path("raw") / str(year) / str(meeting) / endpoint / str(session) / str(driver)
    directory = root / branch
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, prefix=".archive-", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        pq.write_table(
            pa.table({"record_payload": pa.array(values, type=pa.string())}),
            temporary,
            compression="zstd",
        )
        file_hash = checksum(temporary)
        relative = branch / f"{payload_hash}-{file_hash}.parquet"
        temporary.chmod(0o644)
        temporary.replace(root / relative)
        return Archive(relative, file_hash, len(values), payload_hash)
    finally:
        temporary.unlink(missing_ok=True)


def saved_archives(cursor, sessions, *, latest=False):
    distinct = "DISTINCT ON (r.request_fingerprint)" if latest else "DISTINCT ON (r.archive_path)"
    order = "r.request_fingerprint" if latest else "r.archive_path"
    cursor.execute(
        f"""
        SELECT {distinct} r.endpoint, r.archive_path, r.archive_sha256, r.record_count, r.payload_hash
        FROM raw.api_responses r
        WHERE r.archive_path IS NOT NULL AND r.request_params->>'session_key' = ANY(%s)
        ORDER BY {order}, r.response_id DESC
        """,
        (list(map(str, sessions)),),
    )
    return [
        (endpoint, Archive(Path(path), sha, count, payload))
        for endpoint, path, sha, count, payload in cursor
    ]


def merged_records(grouped, archives, root):
    endpoints = {endpoint for endpoint, _ in archives}
    for endpoint in endpoints:
        previous = grouped.get(endpoint, [])
        records = (
            record
            for name, archive in archives
            if name == endpoint
            for record in archive.records(root)
        )
        if previous:

            def key(record):
                row = record["payload"]
                return row.get("session_key"), row.get("driver_number"), row.get("date")

            combined = {key(record): record for record in previous}
            combined.update((key(record), record) for record in records)
            grouped[endpoint] = list(combined.values())
        else:
            grouped[endpoint] = list(records)
