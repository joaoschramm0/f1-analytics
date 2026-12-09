, lap_bounds AS (
    SELECT min(date_start) AS t_start,
        max(date_start + CASE
            WHEN lap_duration > 0 AND lap_duration < 'Infinity'::double precision
                THEN lap_duration * interval '1 second'
            ELSE interval '0 seconds'
        END) AS last_lap_end,
        coalesce(max(lap_number), 0) AS total_laps
    FROM core.laps
    WHERE session_key = $1 AND NOT EXISTS (SELECT 1 FROM stored_live_bounds)
), live_clock AS (
    SELECT s.session_key, s.session_name,
        coalesce(b.t_start, l.t_start) AS t_start,
        coalesce(b.total_laps, l.total_laps) AS total_laps,
        coalesce(b.t_end, CASE WHEN l.t_start IS NOT NULL THEN greatest(l.last_lap_end, (
            SELECT max(m.recorded_at)
            FROM mart.driver_track_metrics m
            WHERE m.session_key = s.session_key AND m.recorded_at >= l.t_start
        )) END) AS t_end
    FROM core.sessions s
    LEFT JOIN stored_live_bounds b USING (session_key)
    CROSS JOIN lap_bounds l
    WHERE s.session_key = $1
)
