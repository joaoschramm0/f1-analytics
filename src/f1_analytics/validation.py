from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import psycopg

from .raw_archive import chunks_dir, saved_archives
from .session_types import session_kind


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    message: str
    count: int | None = None


@dataclass
class ValidationReport:
    scope: dict[str, Any]
    checks: dict[str, Any] = field(default_factory=dict)
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def valid(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "valid": self.valid,
            "checks": self.checks,
            "errors": [asdict(issue) for issue in self.errors],
            "warnings": [asdict(issue) for issue in self.warnings],
        }


class PipelineValidator:
    """Validate the persisted contract between RAW, CORE and MART."""

    _LINEAGE_TABLES = (
        "core.meetings",
        "core.sessions",
        "core.driver_entries",
        "core.laps",
        "core.car_telemetry",
        "core.location_samples",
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
    )

    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    def validate(
        self,
        year: int | None = None,
        meeting_key: int | None = None,
    ) -> ValidationReport:
        scope: dict[str, Any] = {}
        if year is not None:
            scope["year"] = year
        if meeting_key is not None:
            scope["meeting_key"] = meeting_key
        report = ValidationReport(scope)
        meetings = self._meeting_keys(year, meeting_key)
        report.checks["meeting_count"] = len(meetings)
        if not meetings:
            report.issues.append(
                ValidationIssue("error", "no_meetings", "Nenhum meeting encontrado no CORE ou RAW")
            )
            return report

        self._check_runs(report, year, meeting_key)
        self._check_raw_lineage(report, meetings)
        self._check_core_scope(report, meetings)
        self._check_session_completeness(report, meetings)
        self._check_mart_scope(report, meetings)
        self._check_metric_sources(report, meetings)
        self._check_map_quality(report, meetings)
        self._check_timestamps(report, meetings)
        return report

    def _meeting_keys(self, year: int | None, meeting_key: int | None) -> list[int]:
        if meeting_key is not None:
            return [meeting_key]
        if year is None:
            query = "SELECT meeting_key FROM core.meetings ORDER BY meeting_key"
            params: tuple[Any, ...] = ()
        else:
            query = "SELECT meeting_key FROM core.meetings WHERE year = %s ORDER BY meeting_key"
            params = (year,)
        with self.connection.cursor() as cursor:
            cursor.execute(query, params)
            values = [int(row[0]) for row in cursor.fetchall()]
        if values:
            return values

        query = (
            "SELECT record_payload->>'meeting_key' FROM raw.api_records WHERE endpoint = 'meetings'"
        )
        params: tuple[Any, ...] = ()
        if year is not None:
            query += " AND record_payload->>'year' = %s"
            params = (str(year),)
        if meeting_key is not None:
            query += " AND record_payload->>'meeting_key' = %s"
            params = (*params, str(meeting_key))
        with self.connection.cursor() as cursor:
            cursor.execute(query, params)
            return sorted({int(row[0]) for row in cursor.fetchall() if row[0] is not None})

    def _check_runs(
        self, report: ValidationReport, year: int | None, meeting_key: int | None
    ) -> None:
        with self.connection.cursor() as cursor:
            if meeting_key is not None:
                cursor.execute(
                    """
                    SELECT count(*)
                      FROM raw.ingestion_runs ir
                     WHERE ir.scope->>'meeting_key' = %s
                        OR EXISTS (
                            SELECT 1
                              FROM raw.api_responses ar
                              JOIN raw.response_records rr ON rr.response_id = ar.response_id
                              JOIN raw.api_records rec ON rec.record_id = rr.record_id
                             WHERE ar.run_id = ir.run_id
                               AND (rec.record_payload->>'meeting_key' = %s
                                OR rec.record_payload->>'meetingKey' = %s)
                        )
                    """,
                    (str(meeting_key), str(meeting_key), str(meeting_key)),
                )
            elif year is not None:
                cursor.execute(
                    """
                    SELECT count(*)
                      FROM raw.ingestion_runs ir
                     WHERE ir.scope->>'year' = %s
                        OR EXISTS (
                            SELECT 1
                              FROM raw.api_responses ar
                              JOIN raw.response_records rr ON rr.response_id = ar.response_id
                              JOIN raw.api_records rec ON rec.record_id = rr.record_id
                             WHERE ar.run_id = ir.run_id
                               AND rec.record_payload->>'year' = %s
                        )
                    """,
                    (str(year), str(year)),
                )
            else:
                cursor.execute("SELECT count(*) FROM raw.ingestion_runs")
            count = cursor.fetchone()[0]
        report.checks["ingestion_run_count"] = count
        if count == 0:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "missing_ingestion_run",
                    "Não há execução RAW registrada para o escopo informado",
                )
            )
            return
        with self.connection.cursor() as cursor:
            if meeting_key is not None:
                cursor.execute(
                    """
                    SELECT status FROM raw.ingestion_runs
                     WHERE scope->>'meeting_key' = %s
                     ORDER BY started_at DESC LIMIT 1
                    """,
                    (str(meeting_key),),
                )
            elif year is not None:
                cursor.execute(
                    """
                    SELECT status FROM raw.ingestion_runs
                     WHERE scope->>'year' = %s
                     ORDER BY started_at DESC LIMIT 1
                    """,
                    (str(year),),
                )
            else:
                cursor.execute(
                    "SELECT status FROM raw.ingestion_runs ORDER BY started_at DESC LIMIT 1"
                )
            row = cursor.fetchone()
        latest_status = row[0] if row else None
        report.checks["latest_ingestion_status"] = latest_status
        if latest_status == "failed":
            report.issues.append(
                ValidationIssue(
                    "error", "latest_ingestion_failed", "A ingestão mais recente falhou"
                )
            )
        elif latest_status in {"running", "completed_with_errors"}:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "latest_ingestion_incomplete",
                    f"Status da ingestão mais recente: {latest_status}",
                )
            )

    def _check_raw_lineage(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                "SELECT session_key FROM core.sessions WHERE meeting_key = ANY(%s)",
                ([*meetings],),
            )
            session_keys = [str(row[0]) for row in cursor.fetchall()]
            if not session_keys:
                cursor.execute(
                    """
                    SELECT DISTINCT record_payload->>'session_key'
                      FROM raw.api_records
                     WHERE endpoint = 'sessions'
                       AND record_payload->>'meeting_key' = ANY(%s)
                    """,
                    ([str(key) for key in meetings],),
                )
                session_keys = [str(row[0]) for row in cursor.fetchall() if row[0] is not None]

            scope_sql = """
                (ar.record_payload->>'meeting_key' = ANY(%s)
                 OR ar.record_payload->>'meetingKey' = ANY(%s)
                 {session_condition})
            """
            session_condition = (
                " OR ar.record_payload->>'session_key' = ANY(%s)" if session_keys else ""
            )
            scope_sql = scope_sql.format(session_condition=session_condition)
            scope_params: list[Any] = [
                [str(key) for key in meetings],
                [str(key) for key in meetings],
            ]
            if session_keys:
                scope_params.append(session_keys)
            cursor.execute(
                f"SELECT count(*) FROM raw.api_records ar WHERE {scope_sql}",
                scope_params,
            )
            raw_count = cursor.fetchone()[0]
            cursor.execute(
                f"""
                SELECT count(*)
                  FROM raw.response_records rr
                  JOIN raw.api_records ar ON ar.record_id = rr.record_id
                 WHERE {scope_sql}
                """,
                scope_params,
            )
            linked_count = cursor.fetchone()[0]
            archives = saved_archives(cursor, session_keys, latest=True)
        archived_count = 0
        for _, archive in archives:
            try:
                archive.verify(chunks_dir())
            except (OSError, ValueError) as exc:
                report.issues.append(ValidationIssue("error", "invalid_raw_parquet", str(exc)))
            else:
                archived_count += archive.count
        report.checks["raw_record_count"] = raw_count + archived_count
        report.checks["raw_lineage_count"] = linked_count + archived_count
        report.checks["raw_postgres_record_count"] = raw_count
        report.checks["raw_parquet_record_count"] = archived_count
        report.checks["raw_parquet_file_count"] = len(archives)
        if raw_count + archived_count == 0:
            report.issues.append(
                ValidationIssue(
                    "error", "no_raw_records", "Não existem registros RAW para o escopo"
                )
            )
        elif linked_count + archived_count == 0:
            report.issues.append(
                ValidationIssue(
                    "error",
                    "no_raw_lineage",
                    "Os registros RAW não possuem vínculo com respostas de API",
                )
            )

    def _check_core_scope(self, report: ValidationReport, meetings: list[int]) -> None:
        params = ([*meetings],)
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM core.meetings WHERE meeting_key = ANY(%s)", params)
            meeting_count = cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM core.sessions WHERE meeting_key = ANY(%s)", params)
            session_count = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT count(*)
                  FROM core.sessions s
                  LEFT JOIN core.meetings m ON m.meeting_key = s.meeting_key
                 WHERE s.meeting_key = ANY(%s) AND m.meeting_key IS NULL
                """,
                params,
            )
            orphan_sessions = cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM core.laps WHERE meeting_key = ANY(%s)", params)
            lap_count = cursor.fetchone()[0]
            cursor.execute(
                "SELECT count(*) FROM core.session_results WHERE meeting_key = ANY(%s)", params
            )
            result_count = cursor.fetchone()[0]
        report.checks.update(
            {
                "core_meeting_count": meeting_count,
                "core_session_count": session_count,
                "core_lap_count": lap_count,
                "core_result_count": result_count,
                "orphan_session_count": orphan_sessions,
            }
        )
        if meeting_count != len(meetings):
            report.issues.append(
                ValidationIssue(
                    "error",
                    "core_meeting_mismatch",
                    "Nem todos os meetings do escopo estão no CORE",
                    len(meetings) - meeting_count,
                )
            )
        if session_count == 0:
            report.issues.append(
                ValidationIssue("error", "no_core_sessions", "Nenhuma session tratada no CORE")
            )
        if orphan_sessions:
            report.issues.append(
                ValidationIssue(
                    "error",
                    "orphan_sessions",
                    "Existem sessions sem meeting correspondente",
                    orphan_sessions,
                )
            )
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*) FROM (
                    SELECT l.session_key FROM core.laps l
                    LEFT JOIN core.sessions s USING (session_key)
                    WHERE l.meeting_key = ANY(%s) AND s.session_key IS NULL
                    UNION ALL
                    SELECT d.session_key FROM core.driver_entries d
                    LEFT JOIN core.sessions s USING (session_key)
                    WHERE d.meeting_key = ANY(%s) AND s.session_key IS NULL
                    UNION ALL
                    SELECT t.session_key FROM mart.driver_session_summary t
                    LEFT JOIN core.sessions s USING (session_key)
                    WHERE t.meeting_key = ANY(%s) AND s.session_key IS NULL
                ) orphaned
                """,
                (meetings, meetings, meetings),
            )
            orphan_children = cursor.fetchone()[0]
        report.checks["orphan_session_child_count"] = orphan_children
        if orphan_children:
            report.issues.append(
                ValidationIssue(
                    "error",
                    "orphan_session_children",
                    "Existem registros CORE/MART vinculados a sessions ausentes",
                    orphan_children,
                )
            )
        if lap_count == 0:
            report.issues.append(
                ValidationIssue("warning", "no_laps", "Nenhuma volta disponível no escopo")
            )
        if result_count == 0:
            report.issues.append(
                ValidationIssue(
                    "warning", "no_session_results", "Nenhum resultado de session disponível"
                )
            )

    def _check_session_completeness(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT s.session_key,
                       count(DISTINCT d.driver_number) AS drivers,
                       count(DISTINCT (l.driver_number, l.lap_number)) AS laps,
                       count(DISTINCT r.driver_number) AS results,
                       EXISTS (SELECT 1 FROM core.car_telemetry t
                               WHERE t.session_key = s.session_key) AS has_telemetry,
                       s.session_type, s.session_name,
                       (SELECT count(*) FROM core.starting_grid g
                        WHERE g.session_key = s.session_key) AS starting_grid_rows
                  FROM core.sessions s
                  LEFT JOIN core.driver_entries d USING (session_key)
                  LEFT JOIN core.laps l USING (session_key)
                  LEFT JOIN core.session_results r USING (session_key)
                 WHERE s.meeting_key = ANY(%s)
                 GROUP BY s.session_key
                """,
                (meetings,),
            )
            rows = cursor.fetchall()
        report.checks["session_completeness"] = [
            {
                "session_key": row[0],
                "drivers": row[1],
                "laps": row[2],
                "results": row[3],
                "has_telemetry": row[4],
                "session_kind": session_kind({"session_type": row[5], "session_name": row[6]}),
                "starting_grid_rows": row[7],
            }
            for row in rows
        ]
        missing_drivers = sum(row[1] == 0 for row in rows)
        sparse = sum(row[2] == 0 or row[3] == 0 or not row[4] for row in rows)
        if missing_drivers:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "sessions_without_drivers",
                    "Existem sessions sem pilotos tratados",
                    missing_drivers,
                )
            )
        if sparse:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "sessions_missing_essential_data",
                    "Existem sessions sem voltas, resultados ou telemetria",
                    sparse,
                )
            )

    def _check_mart_scope(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*) FROM mart.driver_session_summary
                WHERE meeting_key = ANY(%s)
                """,
                ([*meetings],),
            )
            summary_count = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT count(*)
                  FROM mart.driver_lap_metrics lm
                  JOIN core.sessions s ON s.session_key = lm.session_key
                 WHERE s.meeting_key = ANY(%s)
                """,
                ([*meetings],),
            )
            lap_metric_count = cursor.fetchone()[0]
            cursor.execute(
                """
                SELECT count(*)
                  FROM mart.driver_track_metrics tm
                  JOIN core.sessions s ON s.session_key = tm.session_key
                 WHERE s.meeting_key = ANY(%s)
                """,
                ([*meetings],),
            )
            track_metric_count = cursor.fetchone()[0]
        report.checks.update(
            {
                "mart_session_summary_count": summary_count,
                "mart_lap_metric_count": lap_metric_count,
                "mart_track_metric_count": track_metric_count,
            }
        )
        if summary_count == 0:
            report.issues.append(
                ValidationIssue(
                    "warning", "no_session_summary", "Nenhum resumo de piloto foi publicado"
                )
            )
        if lap_metric_count == 0:
            report.issues.append(
                ValidationIssue(
                    "warning", "no_lap_metrics", "Nenhuma métrica por volta foi publicada"
                )
            )

    def _check_metric_sources(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    (SELECT count(*)
                       FROM mart.driver_lap_metrics lm
                       JOIN core.sessions s USING (session_key)
                       LEFT JOIN core.laps l USING (session_key, driver_number, lap_number)
                      WHERE s.meeting_key = ANY(%s) AND l.session_key IS NULL),
                    (SELECT count(*)
                       FROM mart.driver_track_metrics tm
                       JOIN core.sessions s USING (session_key)
                       LEFT JOIN core.car_telemetry t
                         USING (session_key, driver_number, recorded_at)
                      WHERE s.meeting_key = ANY(%s) AND t.session_key IS NULL)
                """,
                (meetings, meetings),
            )
            lap_without_source, track_without_source = cursor.fetchone()
        report.checks["lap_metrics_without_source"] = lap_without_source
        report.checks["track_metrics_without_source"] = track_without_source
        missing = lap_without_source + track_without_source
        if missing:
            report.issues.append(
                ValidationIssue(
                    "error",
                    "metrics_without_source",
                    "Existem métricas publicadas sem registro CORE de origem",
                    missing,
                )
            )

    def _check_map_quality(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*) FILTER (WHERE tm.map_match_quality = 'matched'), count(*)
                  FROM mart.driver_track_metrics tm
                  JOIN core.sessions s ON s.session_key = tm.session_key
                 WHERE s.meeting_key = ANY(%s)
                """,
                ([*meetings],),
            )
            matched, total = cursor.fetchone()
        report.checks["track_matched_count"] = matched
        report.checks["track_metric_count"] = total
        ratio = matched / total if total else None
        report.checks["track_match_ratio"] = ratio
        if total and not matched:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "no_map_matches",
                    "Existem métricas de pista, mas nenhuma foi associada ao mapa",
                )
            )
        elif ratio is not None and ratio < 0.5:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "low_map_match_ratio",
                    "Menos de 50% das métricas de pista foram associadas ao mapa",
                    total - matched,
                )
            )

    def _check_timestamps(self, report: ValidationReport, meetings: list[int]) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*) FROM core.sessions
                 WHERE meeting_key = ANY(%s)
                   AND (date_start IS NOT NULL AND date_end IS NOT NULL AND date_end < date_start)
                """,
                ([*meetings],),
            )
            invalid_sessions = cursor.fetchone()[0]
        report.checks["invalid_session_timestamp_count"] = invalid_sessions
        if invalid_sessions:
            report.issues.append(
                ValidationIssue(
                    "error",
                    "invalid_session_timestamps",
                    "Existem sessions com date_end anterior a date_start",
                    invalid_sessions,
                )
            )
