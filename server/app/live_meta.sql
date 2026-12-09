SELECT json_build_object(
    'sessionKey', c.session_key,
    'sessionName', c.session_name,
    'tStart', c.t_start,
    'tEnd', c.t_end,
    'durationS', round(extract(epoch FROM c.t_end - c.t_start), 2),
    'totalLaps', c.total_laps,
    'avgLaneDuration', pits.avg_lane_duration,
    'drivers', coalesce((
        SELECT json_agg(json_build_object(
            'number', driver_number, 'name', full_name, 'acronym', name_acronym,
            'team', team_name, 'teamColour', team_colour
        ) ORDER BY driver_number)
        FROM core.driver_entries WHERE session_key = c.session_key
    ), '[]'::json),
    'laps', coalesce((
        SELECT json_agg(json_build_object(
            'driver', l.driver_number, 'lap', l.lap_number,
            'startS', round(extract(epoch FROM l.date_start - c.t_start), 2),
            'duration', l.lap_duration,
            's1', l.duration_sector_1, 's2', l.duration_sector_2, 's3', l.duration_sector_3,
            'compound', st.compound, 'pitOut', coalesce(l.is_pit_out_lap, false)
        ) ORDER BY round(extract(epoch FROM l.date_start - c.t_start), 2), l.driver_number, l.lap_number)
        FROM core.laps l
        LEFT JOIN LATERAL (
            SELECT nullif(btrim(s.compound), '') AS compound
            FROM core.stints s
            WHERE s.session_key = l.session_key AND s.driver_number = l.driver_number
                AND l.lap_number BETWEEN s.lap_start AND s.lap_end
            ORDER BY s.stint_number DESC
            LIMIT 1
        ) st ON true
        WHERE l.session_key = c.session_key AND l.date_start IS NOT NULL
    ), '[]'::json),
    'stints', coalesce((
        SELECT json_agg(json_build_object(
            'driver', driver_number, 'stint', stint_number, 'compound', nullif(btrim(compound), ''),
            'lapStart', lap_start, 'lapEnd', lap_end, 'tyreAge', tyre_age_at_start
        ) ORDER BY driver_number, stint_number)
        FROM core.stints WHERE session_key = c.session_key
    ), '[]'::json),
    'pitStops', coalesce(pits.events, '[]'::json),
    'raceControl', coalesce((
        SELECT json_agg(json_build_object(
            'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
            'lap', lap_number, 'category', category, 'flag', flag,
            'scope', scope, 'driver', driver_number, 'message', message
        ) ORDER BY recorded_at, race_control_event_id)
        FROM core.race_control_events
        WHERE session_key = c.session_key AND recorded_at IS NOT NULL AND c.t_start IS NOT NULL
    ), '[]'::json),
    'overtakes', coalesce((
        SELECT json_agg(json_build_object(
            'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
            'overtaking', overtaking_driver_number, 'overtaken', overtaken_driver_number,
            'position', position
        ) ORDER BY recorded_at, overtake_id)
        FROM core.overtakes
        WHERE session_key = c.session_key AND recorded_at IS NOT NULL AND c.t_start IS NOT NULL
    ), '[]'::json),
    'weather', coalesce((
        SELECT json_agg(json_build_object(
            'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
            'airTemp', air_temperature, 'trackTemp', track_temperature,
            'rainfall', rainfall, 'windSpeed', wind_speed, 'windDirection', wind_direction
        ) ORDER BY recorded_at)
        FROM core.weather WHERE session_key = c.session_key AND c.t_start IS NOT NULL
    ), '[]'::json),
    'positions', coalesce((
        SELECT json_agg(json_build_object(
            'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
            'driver', driver_number, 'position', position
        ) ORDER BY recorded_at, driver_number)
        FROM core.position_samples WHERE session_key = c.session_key AND c.t_start IS NOT NULL
    ), '[]'::json),
    'intervals', coalesce((
        SELECT json_agg(json_build_object(
            'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
            'driver', driver_number, 'intervalS', interval_s,
            'gapS', gap_to_leader_s, 'gapRaw', gap_to_leader_raw
        ) ORDER BY recorded_at, driver_number)
        FROM (
            SELECT DISTINCT ON (driver_number, floor(extract(epoch FROM recorded_at - c.t_start) / 15))
                driver_number, recorded_at, interval_s, gap_to_leader_s, gap_to_leader_raw
            FROM core.interval_samples
            WHERE session_key = c.session_key AND c.t_start IS NOT NULL
            ORDER BY driver_number, floor(extract(epoch FROM recorded_at - c.t_start) / 15), recorded_at DESC
        ) bucketed
    ), '[]'::json)
)
FROM live_clock c
CROSS JOIN LATERAL (
    SELECT json_agg(json_build_object(
        'driver', driver_number, 'lap', lap_number,
        'tS', round(extract(epoch FROM recorded_at - c.t_start), 2),
        'stopDuration', stop_duration, 'laneDuration', lane_duration
    ) ORDER BY recorded_at, driver_number, pit_stop_id)
        FILTER (WHERE recorded_at IS NOT NULL AND c.t_start IS NOT NULL) AS events,
        round((percentile_cont(0.5) WITHIN GROUP (ORDER BY lane_duration)
            FILTER (WHERE lane_duration > 10 AND lane_duration < 60))::numeric, 2) AS avg_lane_duration
    FROM core.pit_stops WHERE session_key = c.session_key
) pits
