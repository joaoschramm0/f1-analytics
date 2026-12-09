, eligible_laps AS (
    SELECT l.session_key, l.driver_number, l.lap_number, l.date_start, l.lap_duration,
        l.duration_sector_1, l.duration_sector_2, l.duration_sector_3,
        l.st_speed, l.i1_speed, l.i2_speed, l.is_pit_out_lap,
        l.segments_sector_1, l.segments_sector_2, l.segments_sector_3
    FROM core.laps l
    LEFT JOIN lap_telemetry lt USING (session_key, driver_number, lap_number)
    WHERE l.session_key = $1
        AND ($2::integer IS NULL OR l.driver_number = $2)
        AND l.date_start IS NOT NULL
        AND l.lap_duration > 0 AND l.lap_duration < 'Infinity'::double precision
        AND l.duration_sector_1 > 0 AND l.duration_sector_1 < 'Infinity'::double precision
        AND l.duration_sector_2 > 0 AND l.duration_sector_2 < 'Infinity'::double precision
        AND l.duration_sector_3 > 0 AND l.duration_sector_3 < 'Infinity'::double precision
        AND coalesce(lt.has_telemetry, (
            SELECT count(*)
            FROM (
                SELECT 1
                FROM mart.driver_track_metrics t
                WHERE t.session_key = l.session_key AND t.driver_number = l.driver_number
                    AND t.lap_number = l.lap_number
                    AND t.recorded_at BETWEEN l.date_start AND l.date_start + l.lap_duration * interval '1 second'
                    AND t.join_quality = 'matched' AND t.map_match_quality = 'matched'
                    AND t.track_position BETWEEN 0 AND 1
                    AND t.speed >= 0 AND t.speed < 'Infinity'::double precision
                LIMIT 2
            ) usable
        ) = 2)
), sessions_laps AS (
    SELECT eligible_laps.*, count(*) OVER (PARTITION BY driver_number) AS total
    FROM eligible_laps
)
