, circuit AS (
    SELECT circuit_key, year
    FROM core.sessions WHERE session_key = $1
), points AS (
    SELECT p.point_index, p.x, p.y, p.track_position,
        min(p.x) OVER () AS x0, min(p.y) OVER () AS y0,
        greatest(max(p.x) OVER () - min(p.x) OVER (),
                 max(p.y) OVER () - min(p.y) OVER ()) AS extent
    FROM core.track_reference_points p JOIN circuit USING (circuit_key, year)
), trace AS (
    SELECT json_agg(json_build_array(
                round((x - x0) / extent * 180)::integer,
                round((1 - (y - y0) / extent) * 180)::integer
            ) ORDER BY point_index) AS track,
        json_agg(track_position ORDER BY point_index) AS fractions
    FROM points
    WHERE point_index % 7 = 0 AND extent > 0 AND track_position BETWEEN 0 AND 1
), corners AS (
    SELECT json_agg(json_build_array(c.corner_number, c.track_position) ORDER BY c.corner_number) AS values
    FROM core.track_corners c JOIN circuit USING (circuit_key, year)
    WHERE c.track_position BETWEEN 0 AND 1
), drivers AS (
    SELECT d.driver_number, d.full_name, d.team_name,
        json_agg(json_build_object(
            'number', l.lap_number,
            'time', l.lap_duration,
            'sectors', json_build_array(l.duration_sector_1, l.duration_sector_2, l.duration_sector_3),
            'compound', nullif(btrim(m.compound), ''),
            'st', l.st_speed
        ) ORDER BY l.lap_number) AS laps
    FROM sessions_laps l
    JOIN core.driver_entries d USING (session_key, driver_number)
    LEFT JOIN mart.driver_lap_metrics m USING (session_key, driver_number, lap_number)
    WHERE l.total >= 2
    GROUP BY d.driver_number, d.full_name, d.team_name
)
SELECT json_build_object(
    'circuitLength', $3::integer,
    'track', trace.track,
    'fractions', trace.fractions,
    'corners', corners.values,
    'drivers', (
        SELECT json_agg(json_build_object(
            'number', driver_number,
            'name', initcap(full_name),
            'team', team_name,
            'laps', laps,
            'history', (
                SELECT json_agg(json_build_object(
                    'number', h.lap_number,
                    'time', CASE WHEN h.lap_duration > 0 AND h.lap_duration < 'Infinity'::double precision
                        THEN h.lap_duration END
                ) ORDER BY h.lap_number)
                FROM core.laps h
                WHERE h.session_key = $1 AND h.driver_number = drivers.driver_number
            )
        ) ORDER BY (driver_number <> 63), driver_number)
        FROM drivers
    )
)
FROM trace CROSS JOIN corners
WHERE trace.track IS NOT NULL AND corners.values IS NOT NULL
    AND EXISTS (SELECT 1 FROM drivers)
