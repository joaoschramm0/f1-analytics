WITH session_info AS (
    SELECT session_key
    FROM core.sessions
    WHERE session_key = $1
), stints_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'stint', stint_number,
            'compound', nullif(btrim(compound), ''),
            'lapStart', lap_start,
            'lapEnd', lap_end,
            'tyreAge', tyre_age_at_start
        ) ORDER BY driver_number, stint_number),
        '[]'::json
    ) AS values
    FROM core.stints
    WHERE session_key = $1
), pit_stops_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'lap', lap_number,
            'stopDuration', stop_duration,
            'laneDuration', lane_duration,
            'recordedAt', recorded_at
        ) ORDER BY lap_number NULLS LAST, recorded_at NULLS LAST, driver_number),
        '[]'::json
    ) AS values,
    round((percentile_cont(0.5) WITHIN GROUP (ORDER BY lane_duration)
        FILTER (WHERE lane_duration > 10 AND lane_duration < 60))::numeric, 2)::double precision AS avg_lane_duration
    FROM core.pit_stops
    WHERE session_key = $1
), laps_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', l.driver_number,
            'lap', l.lap_number,
            'time', l.lap_duration,
            'compound', nullif(btrim(st.compound), ''),
            'stint', st.stint_number,
            'tyreAge', CASE
                WHEN st.lap_start IS NOT NULL THEN COALESCE(st.tyre_age_at_start, 0) + (l.lap_number - st.lap_start)
            END,
            'pitOut', COALESCE(l.is_pit_out_lap, false)
        ) ORDER BY l.driver_number, l.lap_number),
        '[]'::json
    ) AS values
    FROM core.laps l
    LEFT JOIN LATERAL (
        SELECT s.stint_number, s.compound, s.lap_start, s.tyre_age_at_start
        FROM core.stints s
        WHERE s.session_key = l.session_key
            AND s.driver_number = l.driver_number
            AND l.lap_number BETWEEN s.lap_start AND s.lap_end
        ORDER BY s.stint_number DESC
        LIMIT 1
    ) st ON true
    WHERE l.session_key = $1
        AND l.lap_duration > 0 AND l.lap_duration < 'Infinity'::double precision
)
SELECT json_build_object(
    'sessionKey', session_info.session_key,
    'stints', stints_data.values,
    'pitStops', pit_stops_data.values,
    'avgLaneDuration', pit_stops_data.avg_lane_duration,
    'laps', laps_data.values
)
FROM session_info
CROSS JOIN stints_data
CROSS JOIN pit_stops_data
CROSS JOIN laps_data
