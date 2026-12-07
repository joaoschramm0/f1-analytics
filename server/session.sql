, session_info AS (
    SELECT s.session_key, s.session_name, s.session_type, s.meeting_key, m.meeting_name,
        coalesce(s.circuit_key, m.circuit_key) AS circuit_key,
        coalesce(s.year, m.year) AS year,
        coalesce(v.circuit_name, s.circuit_short_name, m.circuit_short_name) AS circuit_name
    FROM core.sessions s
    LEFT JOIN core.meetings m USING (meeting_key)
    LEFT JOIN core.circuit_versions v
        ON v.circuit_key = coalesce(s.circuit_key, m.circuit_key)
        AND v.year = coalesce(s.year, m.year)
    WHERE s.session_key = $1
), points AS (
    SELECT p.point_index, p.x, p.y, p.track_position,
        min(p.x) OVER () AS x0, min(p.y) OVER () AS y0,
        greatest(max(p.x) OVER () - min(p.x) OVER (),
                 max(p.y) OVER () - min(p.y) OVER ()) AS extent
    FROM core.track_reference_points p JOIN session_info USING (circuit_key, year)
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
    FROM core.track_corners c JOIN session_info USING (circuit_key, year)
    WHERE c.track_position BETWEEN 0 AND 1
), drivers AS (
    SELECT d.driver_number, d.full_name, d.name_acronym, d.team_name, d.team_colour,
        sr.position AS result_position,
        min(l.duration_sector_1) AS best_s1,
        min(l.duration_sector_2) AS best_s2,
        min(l.duration_sector_3) AS best_s3,
        json_agg(json_build_object(
            'number', l.lap_number,
            'time', l.lap_duration,
            'sectors', json_build_array(l.duration_sector_1, l.duration_sector_2, l.duration_sector_3),
            'compound', nullif(btrim(COALESCE(m.compound, st.compound)), ''),
            'tyreAge', CASE
                WHEN st.lap_start IS NOT NULL THEN COALESCE(st.tyre_age_at_start, 0) + (l.lap_number - st.lap_start)
                ELSE m.tyre_age_at_start
            END,
            'st', l.st_speed,
            'i1', l.i1_speed,
            'i2', l.i2_speed,
            'pitOut', COALESCE(l.is_pit_out_lap, false),
            'segments', json_build_array(l.segments_sector_1, l.segments_sector_2, l.segments_sector_3),
            'speedMax', m.speed_max,
            'speedAvg', CASE WHEN m.average_speed IS NOT NULL THEN round(m.average_speed::numeric, 2)::double precision END,
            'throttlePct', CASE WHEN m.throttle_percentage IS NOT NULL THEN round(m.throttle_percentage::numeric, 2)::double precision END,
            'brakingEvents', m.braking_events
        ) ORDER BY l.lap_number) AS laps
    FROM sessions_laps l
    JOIN core.driver_entries d USING (session_key, driver_number)
    LEFT JOIN mart.driver_lap_metrics m USING (session_key, driver_number, lap_number)
    LEFT JOIN core.session_results sr USING (session_key, driver_number)
    LEFT JOIN LATERAL (
        SELECT s.compound, s.lap_start, s.tyre_age_at_start
        FROM core.stints s
        WHERE s.session_key = l.session_key
            AND s.driver_number = l.driver_number
            AND l.lap_number BETWEEN s.lap_start AND s.lap_end
        ORDER BY s.stint_number DESC
        LIMIT 1
    ) st ON true
    WHERE l.total >= 1
    GROUP BY d.driver_number, d.full_name, d.name_acronym, d.team_name, d.team_colour, sr.position
)
SELECT json_build_object(
    'sessionKey', session_info.session_key,
    'sessionName', session_info.session_name,
    'sessionType', session_info.session_type,
    -- The map stores decimetres. Corner distances measure from the start line.
    'circuitLength', coalesce(round(coalesce(
        (SELECT max(p.distance_along_track)
            FROM core.track_reference_points p JOIN session_info USING (circuit_key, year)),
        (SELECT max(c.source_track_length / nullif(c.track_position, 0))
            FROM core.track_corners c JOIN session_info USING (circuit_key, year)
            WHERE c.track_position > 0)
    ) / 10)::integer, 5278),
    'circuitName', session_info.circuit_name,
    'meetingName', session_info.meeting_name,
    'meetingKey', session_info.meeting_key,
    'year', session_info.year,
    'track', trace.track,
    'fractions', trace.fractions,
    'corners', corners.values,
    'drivers', (
        SELECT json_agg(json_build_object(
            'number', driver_number,
            'name', initcap(full_name),
            'acronym', name_acronym,
            'team', team_name,
            'teamColour', team_colour,
            'bestSectors', json_build_array(best_s1, best_s2, best_s3),
            'theoreticalBest', CASE
                WHEN best_s1 IS NOT NULL AND best_s2 IS NOT NULL AND best_s3 IS NOT NULL
                THEN round((best_s1 + best_s2 + best_s3)::numeric, 3)::double precision
            END,
            'laps', laps,
            'history', COALESCE((
                SELECT json_agg(json_build_object(
                    'number', h.lap_number,
                    'time', CASE WHEN h.lap_duration > 0 AND h.lap_duration < 'Infinity'::double precision
                        THEN h.lap_duration END,
                    'compound', nullif(btrim(COALESCE(hm.compound, hst.compound)), ''),
                    'pitOut', COALESCE(h.is_pit_out_lap, false)
                ) ORDER BY h.lap_number)
                FROM core.laps h
                LEFT JOIN mart.driver_lap_metrics hm
                    ON hm.session_key = h.session_key
                    AND hm.driver_number = h.driver_number
                    AND hm.lap_number = h.lap_number
                LEFT JOIN LATERAL (
                    SELECT s.compound
                    FROM core.stints s
                    WHERE s.session_key = h.session_key
                        AND s.driver_number = h.driver_number
                        AND h.lap_number BETWEEN s.lap_start AND s.lap_end
                    ORDER BY s.stint_number DESC
                    LIMIT 1
                ) hst ON true
                WHERE h.session_key = $1 AND h.driver_number = drivers.driver_number
            ), '[]'::json)
        ) ORDER BY result_position NULLS LAST, driver_number)
        FROM drivers
    )
)
FROM session_info
CROSS JOIN trace
CROSS JOIN corners
WHERE trace.track IS NOT NULL AND corners.values IS NOT NULL
    AND EXISTS (SELECT 1 FROM drivers)
