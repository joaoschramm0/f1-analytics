"""Verify a meeting's static exports before removing any heavy rows."""

from __future__ import annotations

import json
from fcntl import LOCK_EX, LOCK_SH, flock
from pathlib import Path

from psycopg import sql

from .exporter import RAW_SCOPE_SQL, _legacy_inventory, _raw_scope, file_entry
from .raw_archive import saved_archives

SESSION_TABLES = ("core.car_telemetry", "core.location_samples", "mart.driver_track_metrics")
RAW_KEYS = {
    "raw.response_records": ("record_id", "prune_records"),
    "raw.api_records": ("record_id", "prune_records"),
    "raw.api_responses": ("response_id", "prune_responses"),
}

OWNED_RESPONSE = """
    r.endpoint <> 'circuit_info' AND r.archive_path IS NULL
    AND (r.request_params->>'meeting_key' = %(meeting)s
         OR r.request_params->>'session_key' = ANY(%(sessions)s))
"""

RAW_REMOVAL_COUNTS = f"""
    WITH scoped_records AS MATERIALIZED (
        SELECT record_id FROM raw.api_records
        WHERE ({RAW_SCOPE_SQL}) AND endpoint <> 'circuit_info'
    ), scoped_lineage AS MATERIALIZED (
        SELECT rr.response_id, count(*) AS links
        FROM raw.response_records rr JOIN scoped_records s USING (record_id)
        GROUP BY rr.response_id
    )
    SELECT (SELECT coalesce(sum(links), 0)::bigint FROM scoped_lineage),
           (SELECT count(*) FROM scoped_records),
           (SELECT count(*) FROM raw.api_responses r
            LEFT JOIN scoped_lineage s USING (response_id)
            WHERE {OWNED_RESPONSE}
                AND coalesce(s.links, 0) = (
                    SELECT count(*) FROM raw.response_records rr WHERE rr.response_id = r.response_id
                ))
"""
LIGHT_TABLES = (
    "core.meetings",
    "core.sessions",
    "core.driver_entries",
    "core.circuit_versions",
    "core.track_reference_points",
    "core.track_corners",
    "core.laps",
    "core.stints",
    "core.weather",
    "core.session_results",
    "core.qualifying_results",
    "core.championship_driver_snapshots",
    "core.championship_team_snapshots",
    "core.starting_grid",
    "core.position_samples",
    "core.interval_samples",
    "core.pit_stops",
    "core.race_control_events",
    "core.overtakes",
    "mart.driver_session_summary",
    "mart.driver_lap_metrics",
    "mart.session_live_bounds",
    "raw.ingestion_runs",
)


def _table(name):
    return sql.Identifier(*name.split("."))


def _ensure_files(directory, inventory, relative_paths, cache) -> None:
    for relative in relative_paths:
        key = relative.as_posix()
        path = directory / relative
        if key not in inventory or not path.is_file() or path.is_symlink():
            raise ValueError(f"Arquivo requerido ausente: {key}")
        if key not in cache and file_entry(directory, relative) != inventory[key]:
            raise ValueError(f"Arquivo requerido diverge do manifesto: {key}")
        cache.add(key)


def _check_raw_archive(cursor, directory, inventory, meeting, year, session_keys, parquet, cache):
    cursor.execute(
        f"""
        SELECT endpoint, count(*), min(record_id), max(record_id)
        FROM raw.api_records
        WHERE ({RAW_SCOPE_SQL}) AND endpoint <> 'circuit_info'
        GROUP BY endpoint ORDER BY endpoint
        """,
        {"meeting": str(meeting), "sessions": session_keys},
    )
    archived = cursor.fetchall()
    direct = saved_archives(cursor, session_keys)
    if not archived and not direct:
        raise ValueError("Não há registros RAW do GP para confirmar o arquivo.")
    for endpoint, archive in direct:
        if archive.path.parts[:4] != ("raw", str(year), str(meeting), endpoint):
            raise ValueError(f"Caminho RAW fora do escopo: {archive.path}")
        _ensure_files(directory, inventory, [archive.path], cache)
        if inventory[archive.path.as_posix()]["sha256"] != archive.sha256:
            raise ValueError(f"Arquivo RAW diverge da resposta de ingestão: {archive.path}")
        if parquet.read_metadata(archive.file(directory)).num_rows != archive.count:
            raise ValueError(f"Contagem RAW divergente: {archive.path}")
    for endpoint, count, minimum, maximum in archived:
        if not endpoint.isascii() or not endpoint.replace("_", "").isalnum():
            raise ValueError(f"Endpoint RAW inválido: {endpoint!r}")
        relative = Path("raw") / str(year) / str(meeting) / f"{endpoint}.parquet"
        _ensure_files(directory, inventory, [relative], cache)
        meta = parquet.read_metadata(directory / relative)
        if meta.num_rows != count or meta.num_row_groups < 1:
            raise ValueError(f"O arquivo RAW está desatualizado: {relative.as_posix()}")
        stats = [meta.row_group(i).column(0).statistics for i in range(meta.num_row_groups)]
        if (
            meta.schema.column(0).name != "record_id"
            or any(stat is None or not stat.has_min_max for stat in stats)
            or min(stat.min for stat in stats) != minimum
            or max(stat.max for stat in stats) != maximum
        ):
            raise ValueError(f"Identificadores RAW divergentes: {relative.as_posix()}")


def _check_exports(cursor, directory, meeting, parquet) -> list[int]:
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Manifesto de exportação não encontrado.")
    manifest = json.loads(manifest_path.read_text())
    inventory = manifest.get("artifacts")
    if inventory is None:
        inventory = _legacy_inventory(directory, manifest)
    meeting_meta = next(
        (row for row in manifest["meetings"] if row["meeting_key"] == meeting), None
    )
    if meeting_meta is None:
        raise ValueError("GP ausente no manifesto de exportação.")
    session_meta = {
        row["session_key"]: row for row in manifest["sessions"] if row["meeting_key"] == meeting
    }
    cursor.execute(
        """
        SELECT s.session_key, m.year, s.is_cancelled, b.t_start, b.t_end, b.duration_s,
            b.total_laps, b.window_size_s, b.exported_at, b.heavy_pruned_at
        FROM core.sessions s JOIN core.meetings m USING (meeting_key)
        LEFT JOIN mart.session_live_bounds b USING (session_key)
        WHERE s.meeting_key = %s
        ORDER BY s.session_key
        """,
        (meeting,),
    )
    sessions = cursor.fetchall()
    if not sessions or meeting_meta["year"] != sessions[0][1]:
        raise ValueError("GP sem sessões tratadas ou com ano divergente do manifesto.")
    keys = [row[0] for row in sessions]
    if set(keys) != set(session_meta) or set(map(str, keys)) != set(_raw_scope(cursor, meeting)):
        raise ValueError("O manifesto ou o tratamento não cobre todas as sessões do GP.")
    cache: set[str] = set()
    for key, _, cancelled, start, end, duration, total_laps, window, exported, pruned in sessions:
        if pruned is not None:
            raise ValueError(f"Os dados pesados da sessão {key} já foram limpos.")
        archived = session_meta[key]
        if (
            exported is None
            or archived["t_start"] != (start.isoformat() if start else None)
            or archived["t_end"] != (end.isoformat() if end else None)
            or archived["duration_s"] != duration
            or archived["total_laps"] != total_laps
            or archived.get("window_size_s", manifest.get("window_size_s")) != window
            or not window
            or (not cancelled and (start is None or duration is None or duration <= 0))
        ):
            raise ValueError(f"Exportação incompleta ou desatualizada para a sessão {key}.")
        if start is not None:
            windows = (
                Path("live") / str(key) / f"w_{begin}.json.gz"
                for begin in range(0, int(duration) + 1, window)
            )
            _ensure_files(directory, inventory, windows, cache)
        cursor.execute(
            """
            SELECT driver_number, lap_number, has_telemetry
            FROM mart.driver_lap_metrics WHERE session_key = %s
            """,
            (key,),
        )
        laps = cursor.fetchall()
        if any(flag is None for _, _, flag in laps):
            raise ValueError(f"Há voltas sem verificação de telemetria na sessão {key}.")
        telemetry_paths = (
            Path("telemetry") / str(key) / f"{driver}_{lap}.json.gz"
            for driver, lap, flag in laps
            if flag
        )
        _ensure_files(directory, inventory, telemetry_paths, cache)
    _check_raw_archive(
        cursor, directory, inventory, meeting, sessions[0][1], list(map(str, keys)), parquet, cache
    )
    return keys


def _stage_raw_scope(cursor, meeting: int, sessions: list[int]) -> None:
    scope_args = {"meeting": str(meeting), "sessions": list(map(str, sessions))}
    cursor.execute(
        f"""
        CREATE TEMP TABLE prune_records ON COMMIT DROP AS
        SELECT record_id FROM raw.api_records
        WHERE ({RAW_SCOPE_SQL}) AND endpoint <> 'circuit_info'
        """,
        scope_args,
    )
    cursor.execute("ALTER TABLE prune_records ADD PRIMARY KEY (record_id)")
    cursor.execute("ANALYZE prune_records")
    # Broad requests can contain other GPs. Keep their response metadata and payload.
    cursor.execute(
        f"""
        CREATE TEMP TABLE prune_responses ON COMMIT DROP AS
        SELECT response_id FROM raw.api_responses r
        WHERE {OWNED_RESPONSE}
            AND NOT EXISTS (
                SELECT 1 FROM raw.response_records rr
                WHERE rr.response_id = r.response_id
                    AND NOT EXISTS (
                        SELECT 1 FROM prune_records p WHERE p.record_id = rr.record_id
                    )
            )
        """,
        scope_args,
    )


def _table_sizes(cursor, name, predicate=None, params=(), removed=None) -> dict:
    filter_sql = (
        sql.SQL("count(*) FILTER (WHERE {})").format(predicate) if predicate else sql.SQL("0")
    )
    cursor.execute(
        sql.SQL("SELECT count(*), {} FROM {}").format(filter_sql, _table(name)),
        params,
    )
    total, remove = cursor.fetchone()
    if removed is not None:
        remove = removed
    cursor.execute("SELECT pg_total_relation_size(%s::regclass)", (name,))
    (allocated,) = cursor.fetchone()
    estimated = (allocated * remove + total // 2) // total if total else 0
    return {
        "rows_remove": remove,
        "rows_keep": total - remove,
        "allocated_bytes": allocated,
        "bytes_remove_estimated": estimated,
        "bytes_keep_estimated": allocated - estimated,
    }


def _measure(cursor, meeting, sessions, confirm):
    sizes = {
        name: _table_sizes(cursor, name, sql.SQL("session_key = ANY(%s)"), (sessions,))
        for name in SESSION_TABLES
    }
    if confirm:
        removed_counts = []
        for name, (column, staged) in RAW_KEYS.items():
            cursor.execute(
                sql.SQL("SELECT count(*) FROM {} JOIN {} USING ({})").format(
                    _table(name), sql.Identifier(staged), sql.Identifier(column)
                )
            )
            removed_counts.append(cursor.fetchone()[0])
    else:
        cursor.execute(
            RAW_REMOVAL_COUNTS,
            {"meeting": str(meeting), "sessions": list(map(str, sessions))},
        )
        removed_counts = cursor.fetchone()
    sizes.update(
        {
            name: _table_sizes(cursor, name, removed=count)
            for name, count in zip(RAW_KEYS, removed_counts, strict=True)
        }
    )
    sizes.update({name: _table_sizes(cursor, name) for name in LIGHT_TABLES})
    return sizes


def _delete(cursor, sessions, report):
    for name, (column, staged) in RAW_KEYS.items():
        cursor.execute(
            sql.SQL("DELETE FROM {} AS t USING {} AS p WHERE t.{} = p.{}").format(
                _table(name), sql.Identifier(staged), sql.Identifier(column), sql.Identifier(column)
            )
        )
        if cursor.rowcount != report[name]["rows_remove"]:
            raise RuntimeError(f"Deleção divergente da previsão em {name}.")
    for name in SESSION_TABLES:
        cursor.execute(
            sql.SQL("DELETE FROM {} WHERE session_key = ANY(%s)").format(_table(name)),
            (sessions,),
        )
        if cursor.rowcount != report[name]["rows_remove"]:
            raise RuntimeError(f"Deleção divergente da previsão em {name}.")
    cursor.execute(
        "UPDATE mart.session_live_bounds SET heavy_pruned_at = clock_timestamp() "
        "WHERE session_key = ANY(%s)",
        (sessions,),
    )


def prune_heavy(connection, meeting_key: int, chunks_dir: Path, *, confirm: bool = False) -> dict:
    """Dry-run by default. Validate all files and remove rows in one transaction."""
    try:
        from pyarrow import parquet
    except ImportError as exc:
        raise ValueError("Instale f1-analytics[export] para validar o arquivo RAW.") from exc
    directory = Path(chunks_dir)
    if not directory.is_dir():
        raise ValueError("Diretório de chunks não encontrado.")

    with connection.transaction(), connection.cursor() as cursor:
        if confirm:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        else:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute("SET LOCAL statement_timeout = '5min'")
        cursor.execute("SET LOCAL work_mem = '128MB'")
        cursor.execute("""
            SELECT count(*) FROM information_schema.columns
            WHERE table_schema = 'mart'
                AND ((table_name = 'driver_lap_metrics' AND column_name = 'has_telemetry')
                    OR (table_name = 'session_live_bounds' AND column_name IN ('exported_at', 'heavy_pruned_at')))
        """)
        if cursor.fetchone()[0] != 3:
            raise ValueError(
                "Schema de exportação ausente ou desatualizado. Execute init separadamente."
            )
        if confirm:
            tables = (
                *SESSION_TABLES,
                *RAW_KEYS,
                "core.sessions",
                "mart.driver_lap_metrics",
                "mart.session_live_bounds",
            )
            cursor.execute(
                sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
                    sql.SQL(", ").join(_table(name) for name in sorted(tables))
                )
            )
        with (directory / ".manifest.lock").open("a") as lock:
            flock(lock, LOCK_EX if confirm else LOCK_SH)
            sessions = _check_exports(cursor, directory, meeting_key, parquet)
            if confirm:
                _stage_raw_scope(cursor, meeting_key, sessions)
            tables = _measure(cursor, meeting_key, sessions, confirm)
            if confirm:
                _delete(cursor, sessions, tables)

    totals = {key: sum(row[key] for row in tables.values()) for key in next(iter(tables.values()))}
    totals.update(
        {
            "mb_remove_estimated": totals["bytes_remove_estimated"] / 1_000_000,
            "mb_keep_estimated": totals["bytes_keep_estimated"] / 1_000_000,
        }
    )
    return {
        "meeting_key": meeting_key,
        "dry_run": not confirm,
        "sessions": sessions,
        "byte_estimate": "Alocação física por tabela ponderada pela fração de linhas. DELETE não reduz imediatamente o tamanho em disco.",
        "totals": totals,
        "tables": tables,
    }
