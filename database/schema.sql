CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;

CREATE TABLE IF NOT EXISTS raw.ingestion_runs (
    run_id UUID PRIMARY KEY,
    source TEXT NOT NULL,
    scope JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'completed_with_errors', 'failed')),
    pipeline_version TEXT NOT NULL,
    requested_count INTEGER NOT NULL DEFAULT 0,
    successful_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    processed_record_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS raw.api_responses (
    response_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES raw.ingestion_runs(run_id),
    endpoint TEXT NOT NULL,
    request_url TEXT NOT NULL,
    request_params JSONB NOT NULL DEFAULT '{}'::jsonb,
    request_fingerprint CHAR(64) NOT NULL,
    attempt SMALLINT NOT NULL DEFAULT 1,
    http_status SMALLINT,
    fetched_at TIMESTAMPTZ NOT NULL,
    latency_ms INTEGER,
    response_payload JSONB,
    payload_hash CHAR(64),
    record_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    CHECK (response_payload IS NOT NULL OR error_message IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS api_responses_run_idx
    ON raw.api_responses (run_id, endpoint, fetched_at);
CREATE INDEX IF NOT EXISTS api_responses_request_idx
    ON raw.api_responses (endpoint, request_fingerprint, attempt);

CREATE TABLE IF NOT EXISTS raw.api_records (
    record_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    endpoint TEXT NOT NULL,
    source_key JSONB NOT NULL,
    source_key_hash CHAR(64) NOT NULL,
    record_payload JSONB NOT NULL,
    record_hash CHAR(64) NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    UNIQUE (endpoint, source_key_hash, record_hash)
);

CREATE INDEX IF NOT EXISTS api_records_source_key_idx
    ON raw.api_records (endpoint, source_key_hash, first_seen_at DESC);
CREATE INDEX IF NOT EXISTS api_records_payload_idx
    ON raw.api_records USING GIN (record_payload jsonb_path_ops);

CREATE TABLE IF NOT EXISTS raw.response_records (
    response_id BIGINT NOT NULL REFERENCES raw.api_responses(response_id),
    record_id BIGINT NOT NULL REFERENCES raw.api_records(record_id),
    PRIMARY KEY (response_id, record_id)
);

CREATE TABLE IF NOT EXISTS core.meetings (
    meeting_key BIGINT PRIMARY KEY,
    year INTEGER NOT NULL,
    meeting_name TEXT,
    meeting_official_name TEXT,
    location TEXT,
    country_key INTEGER,
    country_code TEXT,
    country_name TEXT,
    circuit_key INTEGER,
    circuit_short_name TEXT,
    circuit_type TEXT,
    circuit_info_url TEXT,
    gmt_offset TEXT,
    date_start TIMESTAMPTZ,
    date_end TIMESTAMPTZ,
    is_cancelled BOOLEAN,
    raw_record_id BIGINT
);

CREATE TABLE IF NOT EXISTS core.sessions (
    session_key BIGINT PRIMARY KEY,
    meeting_key BIGINT NOT NULL,
    session_type TEXT,
    session_name TEXT,
    date_start TIMESTAMPTZ,
    date_end TIMESTAMPTZ,
    circuit_key INTEGER,
    circuit_short_name TEXT,
    country_name TEXT,
    location TEXT,
    year INTEGER,
    is_cancelled BOOLEAN,
    raw_record_id BIGINT
);

CREATE INDEX IF NOT EXISTS sessions_meeting_idx ON core.sessions (meeting_key, session_type);

CREATE TABLE IF NOT EXISTS core.driver_entries (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    full_name TEXT,
    name_acronym TEXT,
    broadcast_name TEXT,
    first_name TEXT,
    last_name TEXT,
    team_name TEXT,
    team_colour TEXT,
    country_code TEXT,
    headshot_url TEXT,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number)
);

CREATE TABLE IF NOT EXISTS core.circuit_versions (
    circuit_key INTEGER NOT NULL,
    year INTEGER NOT NULL,
    circuit_name TEXT,
    meeting_key BIGINT,
    rotation INTEGER,
    raw_record_id BIGINT,
    PRIMARY KEY (circuit_key, year)
);

CREATE TABLE IF NOT EXISTS core.track_reference_points (
    circuit_key INTEGER NOT NULL,
    year INTEGER NOT NULL,
    point_index INTEGER NOT NULL,
    x DOUBLE PRECISION NOT NULL,
    y DOUBLE PRECISION NOT NULL,
    source_track_position_time DOUBLE PRECISION,
    distance_along_track DOUBLE PRECISION,
    track_position DOUBLE PRECISION,
    PRIMARY KEY (circuit_key, year, point_index)
);

CREATE TABLE IF NOT EXISTS core.track_corners (
    circuit_key INTEGER NOT NULL,
    year INTEGER NOT NULL,
    corner_number INTEGER NOT NULL,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    source_track_length DOUBLE PRECISION,
    track_position DOUBLE PRECISION,
    PRIMARY KEY (circuit_key, year, corner_number)
);

CREATE TABLE IF NOT EXISTS core.laps (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    lap_number INTEGER NOT NULL,
    meeting_key BIGINT,
    date_start TIMESTAMPTZ,
    duration_sector_1 DOUBLE PRECISION,
    duration_sector_2 DOUBLE PRECISION,
    duration_sector_3 DOUBLE PRECISION,
    i1_speed DOUBLE PRECISION,
    i2_speed DOUBLE PRECISION,
    is_pit_out_lap BOOLEAN,
    lap_duration DOUBLE PRECISION,
    segments_sector_1 JSONB,
    segments_sector_2 JSONB,
    segments_sector_3 JSONB,
    st_speed DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, lap_number)
);

CREATE INDEX IF NOT EXISTS laps_session_time_idx ON core.laps (session_key, date_start);

CREATE TABLE IF NOT EXISTS core.car_telemetry (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    meeting_key BIGINT,
    n_gear INTEGER,
    speed DOUBLE PRECISION,
    drs INTEGER,
    throttle DOUBLE PRECISION,
    brake DOUBLE PRECISION,
    rpm DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, recorded_at)
);

CREATE INDEX IF NOT EXISTS car_telemetry_session_time_idx
    ON core.car_telemetry (session_key, driver_number, recorded_at);

CREATE TABLE IF NOT EXISTS core.location_samples (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    meeting_key BIGINT,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    z DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, recorded_at)
);

CREATE INDEX IF NOT EXISTS location_session_time_idx
    ON core.location_samples (session_key, driver_number, recorded_at);

CREATE TABLE IF NOT EXISTS core.stints (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    stint_number INTEGER NOT NULL,
    meeting_key BIGINT,
    lap_start INTEGER,
    lap_end INTEGER,
    compound TEXT,
    tyre_age_at_start INTEGER,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, stint_number)
);

CREATE TABLE IF NOT EXISTS core.weather (
    session_key BIGINT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    meeting_key BIGINT,
    air_temperature DOUBLE PRECISION,
    track_temperature DOUBLE PRECISION,
    humidity DOUBLE PRECISION,
    pressure DOUBLE PRECISION,
    rainfall DOUBLE PRECISION,
    wind_direction DOUBLE PRECISION,
    wind_speed DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, recorded_at)
);

CREATE TABLE IF NOT EXISTS core.session_results (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    position INTEGER,
    number_of_laps INTEGER,
    dnf BOOLEAN,
    dns BOOLEAN,
    dsq BOOLEAN,
    result_time_s DOUBLE PRECISION,
    result_time_kind TEXT,
    gap_to_leader_raw TEXT,
    gap_to_leader_s DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number)
);

CREATE TABLE IF NOT EXISTS core.qualifying_results (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    phase TEXT NOT NULL,
    duration_s DOUBLE PRECISION,
    gap_to_leader_raw TEXT,
    gap_to_leader_s DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, phase)
);

CREATE TABLE IF NOT EXISTS core.championship_driver_snapshots (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    position_start INTEGER,
    position_current INTEGER,
    points_start DOUBLE PRECISION,
    points_current DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number)
);

CREATE TABLE IF NOT EXISTS core.championship_team_snapshots (
    session_key BIGINT NOT NULL,
    team_name TEXT NOT NULL,
    meeting_key BIGINT,
    position_start INTEGER,
    position_current INTEGER,
    points_start DOUBLE PRECISION,
    points_current DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, team_name)
);

CREATE TABLE IF NOT EXISTS core.starting_grid (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    position INTEGER,
    lap_duration DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number)
);

CREATE TABLE IF NOT EXISTS core.position_samples (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    meeting_key BIGINT,
    position INTEGER,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, recorded_at)
);

CREATE TABLE IF NOT EXISTS core.interval_samples (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    meeting_key BIGINT,
    interval_raw TEXT,
    interval_s DOUBLE PRECISION,
    gap_to_leader_raw TEXT,
    gap_to_leader_s DOUBLE PRECISION,
    raw_record_id BIGINT,
    PRIMARY KEY (session_key, driver_number, recorded_at)
);

CREATE TABLE IF NOT EXISTS core.pit_stops (
    pit_stop_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    recorded_at TIMESTAMPTZ,
    lap_number INTEGER,
    lane_duration DOUBLE PRECISION,
    stop_duration DOUBLE PRECISION,
    raw_record_id BIGINT UNIQUE
);

CREATE TABLE IF NOT EXISTS core.race_control_events (
    race_control_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_key BIGINT NOT NULL,
    driver_number INTEGER,
    meeting_key BIGINT,
    recorded_at TIMESTAMPTZ,
    lap_number INTEGER,
    category TEXT,
    flag TEXT,
    scope TEXT,
    sector INTEGER,
    qualifying_phase INTEGER,
    message TEXT,
    raw_record_id BIGINT UNIQUE
);

CREATE TABLE IF NOT EXISTS core.overtakes (
    overtake_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_key BIGINT NOT NULL,
    meeting_key BIGINT,
    recorded_at TIMESTAMPTZ,
    overtaking_driver_number INTEGER,
    overtaken_driver_number INTEGER,
    position INTEGER,
    raw_record_id BIGINT UNIQUE
);

CREATE TABLE IF NOT EXISTS mart.driver_session_summary (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    meeting_key BIGINT,
    session_type TEXT,
    session_name TEXT,
    lap_count INTEGER,
    best_lap_s DOUBLE PRECISION,
    best_sector_1_s DOUBLE PRECISION,
    best_sector_2_s DOUBLE PRECISION,
    best_sector_3_s DOUBLE PRECISION,
    speed_max DOUBLE PRECISION,
    speed_trap_max DOUBLE PRECISION,
    average_speed DOUBLE PRECISION,
    throttle_percentage DOUBLE PRECISION,
    braking_events INTEGER,
    result_position INTEGER,
    result_gap_s DOUBLE PRECISION,
    raw_metric_version TEXT NOT NULL,
    PRIMARY KEY (session_key, driver_number)
);

CREATE TABLE IF NOT EXISTS mart.driver_lap_metrics (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    lap_number INTEGER NOT NULL,
    lap_duration DOUBLE PRECISION,
    sector_1_delta_s DOUBLE PRECISION,
    sector_2_delta_s DOUBLE PRECISION,
    sector_3_delta_s DOUBLE PRECISION,
    speed_max DOUBLE PRECISION,
    average_speed DOUBLE PRECISION,
    throttle_percentage DOUBLE PRECISION,
    braking_events INTEGER,
    compound TEXT,
    tyre_age_at_start INTEGER,
    metric_quality TEXT,
    raw_metric_version TEXT NOT NULL,
    PRIMARY KEY (session_key, driver_number, lap_number)
);

CREATE TABLE IF NOT EXISTS mart.driver_track_metrics (
    session_key BIGINT NOT NULL,
    driver_number INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    lap_number INTEGER,
    track_position DOUBLE PRECISION,
    distance_along_track DOUBLE PRECISION,
    corner_number INTEGER,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    z DOUBLE PRECISION,
    speed DOUBLE PRECISION,
    throttle DOUBLE PRECISION,
    brake DOUBLE PRECISION,
    rpm DOUBLE PRECISION,
    gear INTEGER,
    drs INTEGER,
    map_match_quality TEXT,
    join_quality TEXT,
    raw_metric_version TEXT NOT NULL,
    PRIMARY KEY (session_key, driver_number, recorded_at)
);

CREATE INDEX IF NOT EXISTS driver_track_metrics_position_idx
    ON mart.driver_track_metrics (session_key, lap_number, track_position);
