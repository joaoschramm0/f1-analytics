WITH lap_bounds AS (
    SELECT min(date_start) AS t_start,
        max(date_start + CASE
            WHEN lap_duration > 0 AND lap_duration < 'Infinity'::double precision
                THEN lap_duration * interval '1 second'
            ELSE interval '0 seconds'
        END) AS last_lap_end,
        coalesce(max(lap_number), 0) AS total_laps
    FROM core.laps
    WHERE session_key = $1
), live_clock AS (
    SELECT s.session_key, s.session_name, l.t_start, l.total_laps,
        CASE WHEN l.t_start IS NOT NULL THEN greatest(l.last_lap_end, (
            SELECT max(m.recorded_at)
            FROM mart.driver_track_metrics m
            WHERE m.session_key = s.session_key AND m.recorded_at >= l.t_start
        )) END AS t_end
    FROM core.sessions s
    CROSS JOIN lap_bounds l
    WHERE s.session_key = $1
)
