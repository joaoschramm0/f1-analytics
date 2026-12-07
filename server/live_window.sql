SELECT DISTINCT ON (driver_number, floor(t_s * 2))
    driver_number, t_s::double precision, round(track_position::numeric, 5)::double precision,
    speed, gear::double precision, throttle, brake, rpm, lap_number::double precision
FROM (
    SELECT driver_number, extract(epoch FROM recorded_at - $2::timestamptz) AS t_s,
        track_position, speed, gear, throttle, brake, rpm, lap_number, recorded_at
    FROM mart.driver_track_metrics
    WHERE session_key = $1 AND recorded_at BETWEEN $3 AND $4
) samples
WHERE t_s::double precision BETWEEN $5 AND $6
ORDER BY driver_number, floor(t_s * 2), (track_position IS NULL), recorded_at
