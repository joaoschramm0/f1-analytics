"""Shared telemetry eligibility and live clock for treatment and static exports."""

# Keep these conditions aligned with the API's eligibility and telemetry queries.
ELIGIBLE_LAP = """
    l.date_start IS NOT NULL
    AND l.lap_duration > 0 AND l.lap_duration < 'Infinity'::double precision
    AND l.duration_sector_1 > 0 AND l.duration_sector_1 < 'Infinity'::double precision
    AND l.duration_sector_2 > 0 AND l.duration_sector_2 < 'Infinity'::double precision
    AND l.duration_sector_3 > 0 AND l.duration_sector_3 < 'Infinity'::double precision
"""

USABLE_SAMPLE = """
    t.session_key = l.session_key AND t.driver_number = l.driver_number
    AND t.lap_number = l.lap_number
    AND t.recorded_at BETWEEN l.date_start AND l.date_start + l.lap_duration * interval '1 second'
    AND t.join_quality = 'matched' AND t.map_match_quality = 'matched'
    AND t.track_position BETWEEN 0 AND 1
    AND t.speed >= 0 AND t.speed < 'Infinity'::double precision
"""

REFRESH_LAP_TELEMETRY = f"""
    WITH availability AS MATERIALIZED (
        SELECT m.driver_number, m.lap_number,
            EXISTS (
                SELECT 1
                FROM core.laps l
                JOIN core.driver_entries d USING (session_key, driver_number)
                WHERE l.session_key = m.session_key
                    AND l.driver_number = m.driver_number AND l.lap_number = m.lap_number
                    AND {ELIGIBLE_LAP}
                    AND EXISTS (
                        SELECT 1 FROM mart.driver_track_metrics t
                        WHERE {USABLE_SAMPLE}
                        OFFSET 1
                    )
            ) AS available
        FROM mart.driver_lap_metrics m
        WHERE m.session_key = %s
    )
    UPDATE mart.driver_lap_metrics m
    SET has_telemetry = a.available
    FROM availability a
    WHERE m.session_key = %s AND m.driver_number = a.driver_number AND m.lap_number = a.lap_number
        AND m.has_telemetry IS DISTINCT FROM a.available
"""

REFRESH_BOUNDS = """
    WITH lap_bounds AS (
        SELECT min(date_start) AS t_start,
            max(date_start + CASE
                WHEN lap_duration > 0 AND lap_duration < 'Infinity'::double precision
                    THEN lap_duration * interval '1 second'
                ELSE interval '0 seconds'
            END) AS last_lap_end,
            coalesce(max(lap_number), 0) AS total_laps
        FROM core.laps
        WHERE session_key = %(session)s
    ), bounds AS (
        SELECT s.session_key, l.t_start, l.total_laps,
            greatest(l.last_lap_end, (
                SELECT max(t.recorded_at)
                FROM mart.driver_track_metrics t
                WHERE t.session_key = s.session_key AND t.recorded_at >= l.t_start
            )) AS t_end
        FROM core.sessions s CROSS JOIN lap_bounds l
        WHERE s.session_key = %(session)s
    )
    INSERT INTO mart.session_live_bounds
        (session_key, t_start, t_end, duration_s, total_laps, window_size_s)
    SELECT session_key, t_start, t_end, coalesce(extract(epoch FROM t_end - t_start), 0),
        total_laps, coalesce(%(window)s, 60)
    FROM bounds
    ON CONFLICT (session_key) DO UPDATE SET
        t_start = excluded.t_start, t_end = excluded.t_end, duration_s = excluded.duration_s,
        total_laps = excluded.total_laps,
        window_size_s = coalesce(%(window)s, session_live_bounds.window_size_s),
        exported_at = CASE WHEN %(invalidate)s THEN NULL ELSE session_live_bounds.exported_at END,
        heavy_pruned_at = CASE
            WHEN %(invalidate)s THEN NULL ELSE session_live_bounds.heavy_pruned_at
        END
    RETURNING t_start, t_end, duration_s, total_laps
"""


def refresh_live_metadata(cursor, session_key: int, *, window_size=None, invalidate_export=False):
    """Refresh one session within the caller's treatment or export transaction."""
    cursor.execute(REFRESH_LAP_TELEMETRY, (session_key, session_key))
    cursor.execute(
        REFRESH_BOUNDS,
        {"session": session_key, "window": window_size, "invalidate": invalidate_export},
    )
    return cursor.fetchone()
