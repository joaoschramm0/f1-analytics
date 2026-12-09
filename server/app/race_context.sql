WITH session_info AS (
    SELECT session_key, meeting_key, session_type, session_name
    FROM core.sessions
    WHERE session_key = $1
), weather_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'recordedAt', recorded_at,
            'airTemp', air_temperature,
            'trackTemp', track_temperature,
            'humidity', humidity,
            'pressure', pressure,
            'rainfall', rainfall,
            'windSpeed', wind_speed,
            'windDirection', wind_direction
        ) ORDER BY recorded_at),
        '[]'::json
    ) AS values
    FROM core.weather
    WHERE session_key = $1
), race_control_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'recordedAt', recorded_at,
            'lap', lap_number,
            'category', category,
            'flag', flag,
            'scope', scope,
            'sector', sector,
            'driver', driver_number,
            'message', message
        ) ORDER BY recorded_at NULLS LAST, race_control_event_id),
        '[]'::json
    ) AS values
    FROM core.race_control_events
    WHERE session_key = $1
), positions_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'recordedAt', recorded_at,
            'position', position
        ) ORDER BY recorded_at, driver_number),
        '[]'::json
    ) AS values
    FROM core.position_samples
    WHERE session_key = $1
), intervals_bucketed AS (
    SELECT DISTINCT ON (driver_number, floor(extract(epoch FROM recorded_at) / 60))
        driver_number, recorded_at, interval_s, interval_raw, gap_to_leader_s, gap_to_leader_raw
    FROM core.interval_samples
    WHERE session_key = $1
    ORDER BY driver_number, floor(extract(epoch FROM recorded_at) / 60), recorded_at DESC
), intervals_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'recordedAt', recorded_at,
            'intervalS', interval_s,
            'intervalRaw', interval_raw,
            'gapS', gap_to_leader_s,
            'gapRaw', gap_to_leader_raw
        ) ORDER BY recorded_at, driver_number),
        '[]'::json
    ) AS values
    FROM intervals_bucketed
), overtakes_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'recordedAt', recorded_at,
            'overtaking', overtaking_driver_number,
            'overtaken', overtaken_driver_number,
            'position', position
        ) ORDER BY recorded_at NULLS LAST, overtake_id),
        '[]'::json
    ) AS values
    FROM core.overtakes
    WHERE session_key = $1
), grid_session AS (
    SELECT g.session_key
    FROM core.starting_grid g
    CROSS JOIN session_info si
    LEFT JOIN core.sessions src ON src.session_key = g.session_key
    WHERE g.session_key = si.session_key
        OR (
            g.meeting_key = si.meeting_key
            AND si.session_name IS DISTINCT FROM 'Race'
            AND (si.session_name = 'Sprint' OR si.session_type = 'Sprint')
            AND src.session_name IN ('Sprint Qualifying', 'Sprint Shootout')
        )
        OR (
            g.meeting_key = si.meeting_key
            AND (si.session_name = 'Race' OR (
                si.session_type = 'Race'
                AND coalesce(si.session_name, '') NOT IN ('Sprint', 'Sprint Qualifying', 'Sprint Shootout')
            ))
            AND src.session_type IS DISTINCT FROM 'Sprint'
            AND src.session_name IS DISTINCT FROM 'Sprint'
            AND src.session_name IS DISTINCT FROM 'Sprint Qualifying'
            AND src.session_name IS DISTINCT FROM 'Sprint Shootout'
        )
    ORDER BY (g.session_key = si.session_key) DESC,
        (src.session_name = 'Qualifying') DESC NULLS LAST,
        src.date_start DESC NULLS LAST, g.session_key DESC
    LIMIT 1
), starting_grid_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', sg.driver_number,
            'position', sg.position,
            'lapDuration', sg.lap_duration
        ) ORDER BY sg.position NULLS LAST, sg.driver_number),
        '[]'::json
    ) AS values
    FROM core.starting_grid sg
    JOIN grid_session gs USING (session_key)
), results_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'position', position,
            'laps', number_of_laps,
            'dnf', COALESCE(dnf, false),
            'dns', COALESCE(dns, false),
            'dsq', COALESCE(dsq, false),
            'timeS', result_time_s,
            'gapRaw', gap_to_leader_raw,
            'gapS', gap_to_leader_s
        ) ORDER BY position NULLS LAST, driver_number),
        '[]'::json
    ) AS values
    FROM core.session_results
    WHERE session_key = $1
), qualifying_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'phase', phase,
            'durationS', duration_s,
            'gapRaw', gap_to_leader_raw,
            'gapS', gap_to_leader_s
        ) ORDER BY phase, duration_s NULLS LAST, driver_number),
        '[]'::json
    ) AS values
    FROM core.qualifying_results
    WHERE session_key = $1
), champ_drivers_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'driver', driver_number,
            'posStart', position_start,
            'posCurrent', position_current,
            'ptsStart', points_start,
            'ptsCurrent', points_current
        ) ORDER BY position_current NULLS LAST, driver_number),
        '[]'::json
    ) AS values
    FROM core.championship_driver_snapshots
    WHERE session_key = $1
), champ_teams_data AS (
    SELECT COALESCE(
        json_agg(json_build_object(
            'team', team_name,
            'posStart', position_start,
            'posCurrent', position_current,
            'ptsStart', points_start,
            'ptsCurrent', points_current
        ) ORDER BY position_current NULLS LAST, team_name),
        '[]'::json
    ) AS values
    FROM core.championship_team_snapshots
    WHERE session_key = $1
)
SELECT json_build_object(
    'sessionKey', session_info.session_key,
    'sessionType', session_info.session_type,
    'sessionName', session_info.session_name,
    'weather', weather_data.values,
    'raceControl', race_control_data.values,
    'positions', positions_data.values,
    'intervals', intervals_data.values,
    'overtakes', overtakes_data.values,
    'startingGrid', starting_grid_data.values,
    'results', results_data.values,
    'qualifying', qualifying_data.values,
    'championshipDrivers', champ_drivers_data.values,
    'championshipTeams', champ_teams_data.values
)
FROM session_info
CROSS JOIN weather_data
CROSS JOIN race_control_data
CROSS JOIN positions_data
CROSS JOIN intervals_data
CROSS JOIN overtakes_data
CROSS JOIN starting_grid_data
CROSS JOIN results_data
CROSS JOIN qualifying_data
CROSS JOIN champ_drivers_data
CROSS JOIN champ_teams_data
